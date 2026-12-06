// The live timeline and on-card journal use observed connection metadata.
import * as fs from 'fs';
import * as ubus from 'ubus';
import * as uloop from 'uloop';

const keep = 50, max_age = 86400, idle = 20, max_pending = 1024;
// An in-progress TCP tuple can disappear for a scan and return with cumulative counters.
const tcp_gap = 12;
let tracked = {}, records = [], serial = 0, boot = '', healthy = false, partial = false;
const generation = sprintf('%d-%d', time(), clock(true)[1]);

// Nearby activity for the same device and positively identified host forms one row.
// Ambiguous and unknown sites can only combine when the server IP itself matches.
let groups = {}, nextGroup = 0;
function groupFlow(r) {
    let known = !r.dns?.shared && length(r.dns?.names) == 1 ? r.dns.names[0] : null;
    let key = (r.mac || r.client)+'|'+(known ? 'host:'+known : 'ip:'+r.ip);
    let g = groups[r.group], oldrx = r.groupRx || 0, oldtx = r.groupTx || 0;
    if (g && g.key != key) {
        let ep = g.servers[r.ip];
        g.rx -= oldrx; g.tx -= oldtx; g.count--;
        ep.rx -= oldrx; ep.tx -= oldtx;
        if (!--ep.count) delete g.servers[r.ip];
        if (!g.count) delete groups[g.id];
        g = null; r.group = null; oldrx = oldtx = 0;
    }
    if (!g) {
        if (r.group && r.rx == oldrx && r.tx == oldtx) return;
        for (let id,candidate in groups) {
            if (candidate.key == key && r.active >= candidate.first-60 &&
                r.first <= candidate.active+60 && (candidate.servers[r.ip] || length(keys(candidate.servers)) < 128) &&
                (!g || candidate.active > g.active)) g = candidate;
        }
        if (!g) {
            let id = generation+'-g'+(++nextGroup);
            g = groups[id] = {id, key, first:r.first, active:r.active, stamp:r.stamp, name:r.device || r.client,
                client:r.client, host:known, fallback:r.ip, shared:!!r.dns?.shared, rx:0, tx:0, count:0, servers:{}};
        }
        g.count++;
        let ep = g.servers[r.ip] ||= {ip:r.ip,rx:0,tx:0,count:0,links:{}};
        ep.count++;
        r.group = g.id;
    }
    let ep = g.servers[r.ip];
    ep.links[r.wan] = true;
    ep.rx += r.rx-oldrx; ep.tx += r.tx-oldtx;
    g.rx += r.rx-oldrx; g.tx += r.tx-oldtx;
    g.first = min(g.first,r.first);
    if(r.active >= g.active) {g.active=r.active;g.stamp=r.stamp;}
    g.shared ||= !!r.dns?.shared; g.name=r.device || g.name;
    r.groupRx = r.rx; r.groupTx = r.tx;
}
function groupList(now) {
    let rows = sort(values(groups),(a,b)=>b.active-a.active);
    for(let g in slice(rows,keep)) delete groups[g.id];
    for(let g in rows) if(now-g.active>max_age) delete groups[g.id];
    return map(filter(slice(rows,0,keep),g=>!!groups[g.id]),g=>({
        id:g.id,device:g.name,client:g.client,host:g.host,ip:g.fallback,shared:g.shared,
        count:g.count,servers:length(keys(g.servers)),rx:g.rx,tx:g.tx,stamp:g.stamp
    }));
}

// Queue cumulative connection observations. Delta columns start at this observer's
// baseline, so summing them across a service restart does not recount existing flows.
const logDir='/usr/share/devnet-traffic/logs', p2uuid='3907d375-a57b-4b1c-9eaa-b600c1f13d85';
const reserve=512*1024*1024, maxQueue=4096;
let waiting={}, waitingCount=0, places={}, approvedCard=false, nextFlush=0;
let disk={state:'Starting',lastWrite:0,dropped:0,partialSamples:0};
function journal(r,state,wall) {
    if(r.logState=='closed' && state=='last seen') state='closed';
    let identity=[r.device,r.mac,join(',',r.dns?.names||[]),!!r.dns?.shared];
    if(r.logState==state && r.logRx==r.rx && r.logTx==r.tx && r.logIdentity==join('|',identity)) return;
    if(!waiting[r.id] && waitingCount>=maxQueue) {if(!r.overflow){disk.dropped++;r.overflow=true;} return;}
    if(!waiting[r.id]) waitingCount++;
    r.logState=state; r.logRx=r.rx; r.logTx=r.tx; r.eventWall=wall; r.logIdentity=join('|',identity);
    waiting[r.id]=r;
}
function iso(t) {
    let d=gmtime(t);
    return sprintf('%04d-%02d-%02dT%02d:%02d:%02dZ',d.year,d.mon,d.mday,d.hour,d.min,d.sec);
}
function cell(val) {
    let s=''+(val??''), parts=[];
    for(let i=0;i<length(s);i++) {
        let c=substr(s,i,1), n=ord(c);
        if(n<32 || n==127) push(parts,' ');
        else if(index('&<>|\\`*_[]!',c)>=0) push(parts,'&#'+n+';');
        else push(parts,c);
    }
    return join('',parts);
}
function getPlaces(bus,ips) {
    let missing=filter(ips,ip=>places[ip]==null);
    if(length(keys(places))>1024) places={};
    for(let start=0; start<length(missing); start+=128) {
        let more=bus.call('devnet.traffic','locations',{ips:slice(missing,start,start+128)});
        for(let ip,v in more?.places||{}) if(v) places[ip]=v;
    }
    return places;
}
function cardReady() {
    let mounts=fs.readfile('/proc/self/mountinfo')||'';
    let ok=match(mounts,/ 179:2 \/ \/overlay rw,[^\n]* - ext4 \/dev\/mmcblk0p2 rw/) &&
        match(mounts,/ \/ \/ rw,[^\n]* - overlay [^\n]*upperdir=\/overlay\/upper[,\n]/);
    if(!ok) {approvedCard=false; disk.state='Paused · application microSD unavailable'; return false;}
    if(!approvedCard) {
        let p=fs.popen('/sbin/block info /dev/mmcblk0p2','r');
        let info=p?.read('all'); if(p) p.close();
        approvedCard=index(info||'','UUID="'+p2uuid+'"')>=0;
    }
    if(!approvedCard) {disk.state='Paused · application card identity mismatch'; return false;}
    let v=fs.statvfs('/overlay');
    if(!v || v.bavail*v.frsize<reserve || v.favail<100) {disk.state='Paused · card space low'; return false;}
    return true;
}
function writeArchive(bus,wall) {
    if(!cardReady()) return;
    let dir=fs.lstat(logDir);
    if(!dir) { fs.mkdir(logDir,0700); dir=fs.lstat(logDir); }
    if(dir?.type!='directory' || dir.uid!=0 || dir.mode!=0700 || fs.realpath(logDir)!=logDir) {
        disk.state='Paused · log directory unavailable'; return;
    }
    if(!waitingCount) {disk.state='Recording'; return;}
    let path=logDir+'/'+substr(iso(wall),0,10)+'.md', st=fs.lstat(path);
    if(st && (st.type!='file' || st.uid!=0 || st.nlink!=1 || st.mode!=0600)) {
        disk.state='Paused · check log file'; return;
    }
    let rows=values(waiting), ips={}; for(let r in rows) ips[r.ip]=true;
    getPlaces(bus,keys(ips));
    let header='# DEV-NET traffic · '+substr(iso(wall),0,10)+' UTC\n\n'+
        'IPv4 WAN connections observed by the router. Sum delta columns for usage. Connection counters are cumulative. Shared DNS names and IP locations are estimates.\n\n'+
        '| Event UTC | First observed UTC | Last receive UTC | Connection ID | Device | LAN IP | MAC | Website or service | Server IP | Estimated location | Transport | Client port | Server port | Uplink | State | Received Δ B | Sent Δ B | Total Δ B | Connection RX B | Connection TX B |\n'+
        '|'+join('|',map(split('12345678901234567890',''),()=> '---'))+'|\n';
    let f=fs.open(path,'a+',0600);
    if(!f || !f.seek(0,2)) { if(f) f.close(); disk.state='Paused · cannot open log'; return; }
    let pos=f.tell(), lines=[];
    // End a torn final row from an interrupted previous boot before appending.
    if(pos && f.seek(-1,2) && f.read(1)!='\n') push(lines,'\n');
    if(!pos) push(lines,header);
    for(let r in rows) {
        let rx=r.rx-r.loggedRx, tx=r.tx-r.loggedTx;
        let host=join(', ',r.dns?.names||[])||'Unknown';
        if(r.dns?.shared) host='Shared IP · '+host;
        push(lines,'| '+join(' | ',map([iso(r.eventWall),iso(r.firstWall),iso(r.stamp),r.id,r.device||r.client,r.client,r.mac,
            host,r.ip,places[r.ip]||'Unknown',r.proto,r.sport,r.port,r.wan,r.logState,rx,tx,rx+tx,r.rx,r.tx],cell))+' |\n');
    }
    let out=join('',lines), ok=f.write(out)==length(out) && f.flush();
    if(!ok) {f.truncate(pos); f.close(); disk.state='Paused · write failed'; return;}
    f.close();
    for(let r in rows) {r.loggedRx=r.rx;r.loggedTx=r.tx;}
    waiting={}; waitingCount=0; disk.state='Recording'; disk.lastWrite=wall;
}

function remember(record, reason) {
    if (record.rx <= record.tx || record.rx <= 0) return;
    groupFlow(record);
    if (record.status == null) push(records, record);
    // Retain the stronger evidence if a closed entry subsequently disappears.
    if (record.status != 'closed') record.status = reason;
}

function resume(record) {
    if (record.status != null)
        records = filter(records, r => r.id != record.id);
    record.status = null;
}

function meterDelta(current, previous) {
    if (current == null) return 0;
    if (previous == null || current < previous) return current;
    return current - previous;
}

function consume(sample, wall) {
    healthy = sample?.accounting == true && type(sample.flows) == 'array' && length(sample.boot) > 0;
    partial = sample?.partial == true;
    if (partial) disk.partialSamples++;
    if (!healthy) return;
    let baseline = boot != sample.boot;
    if (baseline) { tracked = {}; records = []; groups = {}; boot = sample.boot; }
    let now = sample.seconds, fresh = {};
    for (let f in sample.flows) {
        let metered = f[9] != null;
        let key = metered ? join('|',[...slice(f,0,5),f[9]]) : join('|',slice(f,0,6));
        let r = tracked[key];
        let dev = sample.devices?.[f[0]];
        if (r?.missing && (now-r.seen > tcp_gap || (dev?.mac && r.mac && r.mac != dev.mac)))
            r = null;
        if (!metered && r && (f[6] < r.rx || f[7] < r.tx || (r.ended && !f[8]))) {
            journal(r,'tuple replaced',wall); remember(r,'last-seen');
            r = null;
        }
        if (!r) r = {sequence:++serial, id:generation+'-'+serial, client:f[0], ip:f[1], sport:f[2],
            port:f[3], proto:f[4], wan:f[5], rx:0, tx:0, first:now, firstWall:wall, active:now, stamp:wall, status:null,
            loggedRx:baseline?(f[6]||0):0, loggedTx:baseline?(f[7]||0):0};
        // Either direction can independently age out during an asymmetric flow.
        // Keep its last total, then add only new bytes if that direction returns.
        let rx = f[6], tx = f[7];
        if (metered) {
            rx = r.rx + meterDelta(rx,r.rawRx);
            tx = r.tx + meterDelta(tx,r.rawTx);
            r.rawRx = f[6]; r.rawTx = f[7];
        }
        if (r.missing && !f[8] && r.status == 'last-seen' && now-r.active < idle) resume(r);
        delete r.missing;
        let transferred = rx > r.rx || tx > r.tx;
        if (rx > r.rx) {
            if (r.status != 'closed' || (metered && !f[8])) resume(r);
            r.active = now; r.stamp = wall;
        }
        r.rx = rx; r.tx = tx; r.seen = now; r.ended = f[8];
        // A retained TCP counter can outlive a DHCP lease or DNS answer.
        if (!metered || (transferred && (!r.mac || r.mac == dev?.mac))) {
            if (dev?.name) r.device = dev.name;
            if (dev?.mac) r.mac = dev.mac;
        }
        let hint = sample.names?.[r.ip];
        if (hint && (!metered || transferred)) {
            // A different DNS name on the same flow makes its service ambiguous.
            let names = uniq(sort([...(r.dns?.names || []), ...(hint.names || [])]));
            r.dns = {names:slice(names,0,3), shared:hint.shared || r.dns?.shared || length(names)>1};
        }
        if (sample.dnsAvailable) r.dnsAvailable = true;
        if (r.rx <= r.tx && r.status != null) resume(r);
        if (f[8]) remember(r,'closed');
        else if (now-r.active >= idle) remember(r,'idle');
        journal(r, f[8] ? 'closed' : now-r.active >= idle ? 'idle' : 'observed', wall);
        fresh[key] = r;
    }
    let capacity = max_pending - length(keys(fresh));
    for (let key,r in tracked) {
        if (fresh[key]) continue;
        if (!partial && !r.missing) {
            journal(r,'last seen',wall); remember(r,'last-seen'); r.missing = true;
        }
        let retain = r.missing ? r.proto == 'tcp' && !r.ended && now-r.seen <= tcp_gap : now-r.seen <= 120;
        if (capacity > 0 && retain) {
            fresh[key] = r; capacity--;
        }
    }
    tracked = fresh;
    records = filter(records,r=>now-r.active <= max_age);
    sort(records,(a,b)=>a.active == b.active ? b.sequence-a.sequence : b.active-a.active);
    if (length(records) > keep) records = slice(records,0,keep);
    groupList(now);
}

uloop.init();
const bus = ubus.connect();
if (!bus) exit(1);
const api = bus.publish('devnet.history', {
    groups:{args:{ubus_rpc_session:''}, call:()=>({rows:groupList(clock(true)[0]),healthy,partial,
        archive:{state:disk.state,lastWrite:disk.lastWrite,pending:waitingCount,dropped:disk.dropped,partialSamples:disk.partialSamples}})},
    servers:{args:{ubus_rpc_session:'',id:''},call:req=>{
        let g=groups[req.args.id];
        if(!g || req.args.id!=g.id) return {servers:[]};
        let locations=getPlaces(bus,keys(g.servers));
        return {servers:map(values(g.servers),ep=>({ip:ep.ip,rx:ep.rx,tx:ep.tx,count:ep.count,
            links:keys(ep.links),place:locations[ep.ip]||'Unknown'}))};
    }},
    // uhttpd attaches this field after authorizing browser calls through rpcd.
    recent:{args:{ubus_rpc_session:''}, call:() => ({healthy:healthy,partial:partial,
        records:filter(records, r => clock(true)[0]-r.active <= max_age)})}
});
if (!api) exit(1);
const timer = uloop.timer(100, function() {
    // snapshot is an independent rpcd process. It already correlates LAN identity and DNS.
    try { consume(bus.call('devnet.traffic','historySnapshot',{}),time()); }
    catch (_) { healthy = false; }
    let now=clock(true)[0];
    if(now>=nextFlush) {
        try {writeArchive(bus,time());} catch (_) {disk.state='Paused · archive error';}
        nextFlush=now+30;
    }
    this.set(4000);
});
uloop.run();
