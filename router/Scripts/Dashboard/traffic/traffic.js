'use strict';
'require baseclass';
'require rpc';
'require poll';

const snapshot = rpc.declare({object:'devnet.traffic', method:'snapshot', expect:{'':{}}});
const locate = rpc.declare({object:'devnet.traffic', method:'locate', params:['ip'], expect:{'':{}}});
const recent = rpc.declare({object:'devnet.history', method:'groups', expect:{'':{}}});
const servers = rpc.declare({object:'devnet.history',method:'servers',params:['id'],expect:{'':{}}});
const span = 60;
const linkName = {home:'Home Wi-Fi', usb:'OnePlus USB'};
const fmt = n => n == null ? '—' : n >= 1 ? n.toFixed(1) + ' Mbps' : Math.round(n * 1000) + ' kbps';
function bytes(n) {
    let i = 0;
    while (n >= 1024 && i < 4) { n /= 1024; i++; }
    return n.toFixed(i ? 1 : 0) + ' ' + ['B','KiB','MiB','GiB','TiB'][i];
}
function rate(current, prior, dt) {
    return Number.isFinite(current) && Number.isFinite(prior) && current >= prior && dt > 0
        ? (current - prior) * 8 / (dt * 1000000) : null;
}
function make(tag, cls, text) {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text != null) node.textContent = text;
    return node;
}
function setText(node, text) { if (node.textContent !== text) node.textContent = text; }
function chart(names, label) {
    const box=make('div','dt-chart'), legend=make('div','dt-legend');
    const labels=names.map((name,i)=>{
        const line=make('span','dt-key dt-k'+i), value=make('strong','','—');
        line.append(make('i'),make('span','',name),value); legend.append(line); return value;
    });
    const frame=make('div','dt-frame'), axis=make('div','dt-axis');
    const high=make('span'), half=make('span'); axis.append(high,half,make('span','','0'));
    const svg=(name,attrs)=>{
        const n=document.createElementNS('http://www.w3.org/2000/svg',name);
        for (const [key,val] of Object.entries(attrs)) n.setAttribute(key,val);
        return n;
    };
    const graph=svg('svg',{viewBox:'0 0 600 106', preserveAspectRatio:'none',role:'img','aria-label':label});
    for (const y of [3,53,103]) graph.append(svg('line',{x1:0,x2:600,y1:y,y2:y,class:'dt-grid'}));
    const group=svg('g',{}); graph.append(group);
    const paths=names.map((_,i)=>{const p=svg('path',{class:'dt-line dt-l'+i,fill:'none','vector-effect':'non-scaling-stroke'});group.append(p);return p;});
    const age=make('div','dt-times'); age.append(make('span','','60 s ago'),make('span','','30 s'),make('span','','Now'));
    frame.append(axis,graph); box.append(legend,frame,age);
    let last=null;
    function draw(points, t) {
        const max=Math.max(.01,...points.flatMap(p=>p.values.filter(Number.isFinite)));
        const unit=10 ** Math.floor(Math.log10(max));
        const ceil=([1,2,5,10].find(v=>v*unit>=max) || 10)*unit;
        const axisText=n=>Number(n.toPrecision(3)).toString();
        setText(high,axisText(ceil)); setText(half,axisText(ceil/2));
        names.forEach((_,i)=>{
            let pen=false, path='';
            for (const p of points) {
                const v=p.values[i];
                if (v == null) { pen=false; continue; }
                const x=(1-(t-p.t)/span)*600, y=103-v/ceil*100;
                path+=(pen?' L':' M')+x.toFixed(2)+' '+y.toFixed(2);
                if (!pen) path+=' l0.15 0';
                pen=true;
            }
            paths[i].setAttribute('d',path);
            setText(labels[i],fmt(points.length ? points[points.length-1].values[i] : null));
        });
        const elapsed=t-last;
        if (last!=null && elapsed>0 && elapsed<8 && !window.matchMedia('(prefers-reduced-motion: reduce)').matches && group.animate) {
            const px=elapsed/span*graph.getBoundingClientRect().width;
            group.animate([{transform:'translateX('+px+'px)'},{transform:'translateX(0)'}],{duration:500,easing:'ease-out'});
        }
        last=t;
    }
    return {box,draw};
}

// A missing baseline, an absent interface, a reset or a gap has no measurable rate.
function service(f) {
    const h = f.dns;
    if (h?.shared) return 'Shared IP · '+(h.names.length?h.names.join(', '):'multiple DNS names');
    if (h?.names?.length) return h.names[0]+' · router DNS match';
    const portHint = ({'tcp:443':'Usually HTTPS','udp:443':'Often QUIC','tcp:80':'Usually HTTP'})[f.proto+':'+f.port];
    const reason = f.dnsAvailable ? 'No matching DNS name observed' : 'DNS names unavailable';
    return portHint ? reason+' · '+portHint : reason;
}

function collect(raw, previous) {
    const dt=previous && raw.seconds-previous.t;
    const continuous=previous && previous.boot===raw.boot && dt>0 && dt<12;
    const flows=new Map(), devices=new Map();
    for (const tuple of raw.flows) {
        const [client,ip,sport,port,proto,wan,rx,tx]=tuple;
        const key=[client,ip,sport,port,proto,wan].join('|');
        const old=continuous && previous.flows.get(key);
        const down=old ? rate(rx,old.rx,dt) : null, up=old ? rate(tx,old.tx,dt) : null;
        const endpoint={key,client,ip,sport,port,proto,wan,rx,tx,down,up,
            dns:raw.names?.[ip],dnsAvailable:raw.dnsAvailable};
        flows.set(key,endpoint);
        let d=devices.get(client);
        if (!d) {d={down:null,up:null}; devices.set(client,d);}
        if (down!=null) d.down=(d.down||0)+down;
        if (up!=null) d.up=(d.up||0)+up;
    }
    return {t:raw.seconds,boot:raw.boot,rx:[raw.home,raw.usb],flows,devices,labels:raw.devices||{},
        values:[raw.home,raw.usb].map((v,i)=>continuous ? rate(v,previous.rx[i],dt) : null),
        partial:raw.partial,accounting:raw.accounting};
}

function mountRecent(section) {
    const box=make('section','dt-recent'), heading=make('h3','','Recent downloads');
    box.setAttribute('aria-label','Recent downloads');
    const note=make('p','dt-sub','Loading recent downloads…'), list=make('div','dt-rows');
    const archive=make('p','dt-sub');
    const more=make('button','dt-back'); more.type='button'; more.hidden=true;
    box.append(heading,make('p','dt-sub','Connections from one device to the same website within a minute are grouped. Shared or unknown websites are grouped by server IP.'),note,list,more,archive);
    section.append(box);
    let data=[], expanded=false, pending=false, attached=false;
    const nodes=new Map();
    const stamp=seconds=>new Date(seconds*1000).toLocaleString();
    function create(id) {
        const item=make('details','dt-history-item'), summary=make('summary','dt-history-row');
        const main=make('span','dt-row-name'), title=make('strong'), endpoint=make('small'), volume=make('span','dt-row-rate');
        main.append(title,endpoint); summary.append(main,volume,make('span','dt-chevron','›'));
        const details=make('div','dt-group-details'), totals=make('p'), serverList=make('ul');
        details.append(totals,make('strong','','Server IPs'),serverList); item.append(summary,details);
        const row={item,title,endpoint,volume,totals,version:'',shown:null,loading:false};
        row.load=async()=>{
            if(!item.open || row.loading || row.shown===row.version) return;
            row.loading=true;
            const version=row.version;
            try {
                const result=await servers(id);
                if(!Array.isArray(result.servers)) throw Error('Missing servers');
                const entries=result.servers.map(s=>make('li','',s.ip+' · '+s.place+' · '+s.links.map(k=>linkName[k]||k).join(', ')+
                    ' · '+bytes(s.rx+s.tx)+' total ('+bytes(s.rx)+' received, '+bytes(s.tx)+' sent)'));
                serverList.replaceChildren(...(entries.length?entries:[make('li','','This group has left the recent list.')]));
                row.shown=version;
            } catch (_) {serverList.replaceChildren(make('li','','Server details unavailable. Retrying…'));}
            finally {row.loading=false;}
        };
        item.ontoggle=row.load;
        return row;
    }
    function draw() {
        const visible=data.filter((r,i)=>expanded || i<5 || nodes.get(r.id)?.item.open);
        const ids=new Set(visible.map(r=>r.id));
        for (const [id,row] of nodes) if(!ids.has(id)) {row.item.remove(); nodes.delete(id);}
        visible.forEach((r,i)=>{
            let row=nodes.get(r.id);
            if(!row) {row=create(r.id); nodes.set(r.id,row);}
            const name=r.host || (r.shared?'Shared IP · ':'')+r.ip;
            setText(row.title,name);
            const counts=r.count+' connection'+(r.count===1?'':'s')+' · '+r.servers+' server'+(r.servers===1?'':'s');
            setText(row.endpoint,r.device+' · '+counts+' · '+stamp(r.stamp));
            setText(row.volume,bytes(r.rx+r.tx)+' total');
            setText(row.totals,r.device+' · '+r.client+' · '+bytes(r.rx)+' received · '+bytes(r.tx)+' sent');
            row.version=[r.rx,r.tx,r.count,r.servers].join('|'); row.load();
            if (list.children[i]!==row.item) list.insertBefore(row.item,list.children[i]||null);
        });
        more.hidden=data.length<=5;
        setText(more,expanded?'Show fewer downloads':'Show all '+data.length+' downloads');
        more.setAttribute('aria-expanded',String(expanded));
    }
    more.onclick=()=>{expanded=!expanded;draw();};
    async function refresh() {
        if (pending || section.closest("[hidden]") || document.hidden || (attached && !section.isConnected)) return;
        pending=true;
        try {
            const result=await recent();
            if(!Array.isArray(result.rows)) throw new Error('history unavailable');
            data=result.rows;
            const disk=result.archive || {};
            setText(archive,'microSD archive · '+(disk.state||'Unavailable')+
                (disk.lastWrite?' · Last saved '+stamp(disk.lastWrite):'')+
                (disk.dropped?' · Buffer overflow on '+disk.dropped+' connections':'')+
                (disk.partialSamples?' · '+disk.partialSamples+' partial samples':''));

            const status=!result.healthy?'Collection interrupted. Showing retained entries.':
                !data.length?'Waiting for a connection to close or go idle.':'Tap a group for its server IPs and data usage.';
            setText(note,status+(result.partial?' Busy router · partial sample.':'')+' Bytes include network overhead.');
            draw();
        } catch (_) {setText(note,'History temporarily unavailable. Retrying…');}
        finally {pending=false; attached=attached||section.isConnected;}
    }
    refresh(); poll.add(refresh,5);
}

function mount(host) {
    const speed=host.querySelector('.sw-speed');
    if (!speed || host.querySelector('.dt-panel')) return;
    const style=make('link'); style.rel='stylesheet'; style.href=L.resource('wilko-dashboard/traffic.css')+'?v=3'; host.prepend(style);
    const stack=make('div','dt-stack'), section=make('section','dt-panel');
    section.setAttribute('aria-label','Traffic timeline'); speed.replaceWith(stack); stack.append(section,speed);
    const head=make('div','dt-head'), headText=make('div');
    headText.append(make('h2','','Traffic timeline'),make('p','dt-sub','Internet download by uplink · Mbps · Last 60 seconds'));
    const freshness=make('span','dt-fresh','Connecting…'); head.append(headText,freshness);
    const main=chart(['Home Wi-Fi','OnePlus USB'],'Received megabits per second on each WAN interface over 60 seconds');
    const listHead=make('div','dt-head'), idleLabel=make('label','dt-check'), idle=make('input'); idle.type='checkbox';
    idleLabel.append(idle,document.createTextNode(' Include idle')); listHead.append(make('h3','','Device connections'),idleLabel);
    const note=make('p','dt-sub'), rows=make('div','dt-rows');
    section.append(head,main.box,listHead,note,rows);
    const inspector=make('section','dt-inspector'); inspector.hidden=true;
    const ih=make('div','dt-head'), title=make('h3','','Device inspector'); title.tabIndex=-1;
    const back=make('button','dt-back','Back to connections'); back.type='button'; ih.append(title,back);
    const deviceName=make('strong','dt-device'), identity=make('p','dt-sub'), subchart=chart(['Download','Upload'],'Observed LAN device download and upload megabits per second');
    const selectedTitle=make('h4','','Selected connection'), facts=make('dl','dt-facts'), fields={};
    for (const name of ['Server IP','Website or service','Estimated server location','Uplink','Transport','Received','Sent','Download','Upload']) {
        const cell=make('div'), value=make('dd','','—'); cell.append(make('dt','',name),value); facts.append(cell); fields[name]=value;
    }
    const same=make('div','dt-other'), otherLabel=make('h4','','Other connections on this device');
    const foot=make('p','dt-sub','Encrypted traffic hides filenames. Server locations are approximate. ');
    const credit=make('a','','IP Geolocation by DB-IP'); credit.href='https://db-ip.com/'; credit.rel='noreferrer'; credit.target='_blank'; foot.append(credit);
    inspector.append(ih,deviceName,identity,subchart.box,selectedTitle,facts,otherLabel,same,foot); section.append(inspector);
    mountRecent(section);

    const history=[], geo=new Map(), rowNodes=new Map();
    let current=null, selected=null, saved=null, selectedName='', busy=false, valid=false, attached=false;
    const device=(flow)=>current.labels[flow.client]?.name || flow.client;
    const endpoint=(f)=>f.ip+':'+f.port;
    function geoFor(ip) {
        if (geo.has(ip)) return;
        if (geo.size>=128) geo.delete(geo.keys().next().value);
        geo.set(ip,'Looking up…');
        locate(ip).then(r=>{
            if(r.error) throw new Error('lookup unavailable');
            geo.set(ip,r.place || 'Unknown');
            if(saved?.ip===ip) setText(fields['Estimated server location'],geo.get(ip));
        }).catch(()=>{
            geo.delete(ip);
            if(saved?.ip===ip) setText(fields['Estimated server location'],'Lookup unavailable');
        });
    }
    function select(f) {
        selected=f.key; saved=f; selectedName=device(f); inspector.hidden=false;
        showInspector(); renderRows(); title.focus();
    }
    function showInspector() {
        if (!selected || !current) return;
        const live=valid && current.flows.get(selected);
        if(live) {saved=live; selectedName=device(live);}
        const f=saved, mac=current.labels[f.client]?.mac;
        setText(deviceName,selectedName);
        setText(identity,[f.client,mac,valid?(live?'Tracked now':'Last observed · connection ended or outside sample'):'Last observed · sample unavailable'].filter(Boolean).join(' · '));
        subchart.draw(history.map(p=>({t:p.t,values:p.devices.get(f.client) || [null,null]})),current.t);
        const values={'Server IP':f.ip,'Website or service':service(f),'Estimated server location':geo.get(f.ip)||'Looking up…','Uplink':linkName[f.wan],
            'Transport':f.proto.toUpperCase()+' · server port '+f.port+' · local port '+f.sport,
            'Received':bytes(f.rx),'Sent':bytes(f.tx),'Download':fmt(live?f.down:null),'Upload':fmt(live?f.up:null)};
        for (const [key,value] of Object.entries(values)) setText(fields[key],value);
        geoFor(f.ip);
        const peers=valid ? [...current.flows.values()].filter(other=>other.client===f.client && other.key!==selected).sort((a,b)=>(b.down||0)-(a.down||0)).slice(0,5) : [];
        // Reuse buttons while polling so keyboard focus stays on the same connection.
        const existing=new Map([...same.children].map(b=>[b.dataset.key,b]));
        for (const peer of peers) {
            const key=peer.key, b=existing.get(key)||make('button','dt-peer');
            if (!existing.has(key)) {b.type='button'; b.dataset.key=key; b.onclick=()=>{const now=current.flows.get(key); if(now) select(now);}; same.append(b);}
            existing.delete(key); setText(b,endpoint(peer)+' · '+peer.proto.toUpperCase()+' · '+fmt(peer.down));
        }
        for(const b of existing.values()) b.remove();
        otherLabel.hidden=same.hidden=!peers.length;
    }
    back.onclick=()=>{
        const key=selected; selected=null; saved=null; inspector.hidden=true;
        const button=rowNodes.get(key); (button && button.isConnected?button:idle).focus(); renderRows();
    };
    function renderRows() {
        if (!current) return;
        const list=[...current.flows.values()].filter(f=>idle.checked || f.down>0 || f.up>0 || f.key===selected)
            .sort((a,b)=>(b.down||0)-(a.down||0) || (b.up||0)-(a.up||0) || a.key.localeCompare(b.key));
        const shown=list.slice(0,12);
        const hint=!valid?'Waiting for a fresh sample.':!current.accounting?'Connection counters unavailable.':
            !history.some(p=>p.values.some(Number.isFinite))?'Measuring the first interval…':
            !list.length?'No moving connections in this sample. Select Include idle to inspect open connections.':
            'Showing '+shown.length+' of '+list.length+' '+(idle.checked?'tracked':'moving or selected')+' connections. Tap one to inspect.';
        setText(note,hint+' Routed LAN IPv4 TCP/UDP.'+(current.partial?' Partial sample · tracking limit reached.':''));
        if(!valid) {rows.hidden=true; return;} rows.hidden=false;
        const keep=new Set(shown.map(f=>f.key));
        for(const [key,b] of rowNodes) if(!keep.has(key)) {b.remove();rowNodes.delete(key);}
        shown.forEach((f,i)=>{
            let b=rowNodes.get(f.key);
            if (!b) {
                b=make('button','dt-row'); b.type='button'; const text=make('span','dt-row-name');
                text.append(make('strong'),make('small')); b.append(text,make('span','dt-row-rate'),make('span','dt-chevron','›'));
                b.onclick=()=>{const now=current.flows.get(f.key);if(now)select(now);}; rowNodes.set(f.key,b);
            }
            b.setAttribute('aria-expanded',String(selected===f.key));
            const hint=f.dns?.shared?'Shared IP':f.dns?.names?.[0];
            setText(b.children[0].children[0],device(f)); setText(b.children[0].children[1],[endpoint(f),hint,linkName[f.wan],f.proto.toUpperCase()].filter(Boolean).join(' · '));
            setText(b.children[1],fmt(f.down)+' ↓');
            if (rows.children[i]!==b) rows.insertBefore(b,rows.children[i]||null);
        });
    }
    idle.onchange=renderRows;
    async function refresh() {
        if (busy || section.closest("[hidden]") || document.hidden || (attached && !host.isConnected)) return;
        busy=true;
        try {
            const raw=await snapshot();
            if (!raw.boot || !Array.isArray(raw.flows) || !Number.isFinite(raw.seconds)) throw new Error('sample unavailable');
            if(current && (raw.boot!==current.boot || raw.seconds<=current.t || raw.seconds-current.t>=12)) {
                history.length=0;
                if(raw.boot!==current.boot) {selected=null;saved=null;inspector.hidden=true;}
                current=null;
            }
            current=collect(raw,current); valid=true;
            const devices=new Map([...current.devices].map(([ip,d])=>[ip,[d.down,d.up]]));
            history.push({t:current.t,values:current.values,devices});
            while(history.length && current.t-history[0].t>span) history.shift();
            setText(freshness,'Updated '+new Date().toLocaleTimeString());
            main.draw(history,current.t); renderRows(); showInspector();
        } catch (_) {
            valid=false; setText(freshness,'Sample unavailable'); setText(note,'Could not read the router. Retrying…'); rows.hidden=true;
            if(current) showInspector();
        } finally {busy=false; attached=attached||host.isConnected;}
    }
    refresh(); poll.add(refresh,3);
}
return baseclass.extend({mount:mount});
