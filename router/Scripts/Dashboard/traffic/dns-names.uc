// Observe IPv4 answers already emitted by the local resolver while a dashboard is visible.
import * as ubus from 'ubus';
import * as uloop from 'uloop';

const max_ips = 512, max_names = 3, max_age = 600, idle_seconds = 20;
let entries = {}, count = 0, idle_after = 0, listening = false;

function cacheAnswer(row, now) {
    if (row.type != 'A' || type(row.name) != 'string' || type(row.address) != 'string' ||
        type(row.ttl) != 'int' || row.ttl < 0 || length(iptoarr(row.address)) != 4) return;
    let host = replace(lc(row.name), /\.$/, '');
    if (!length(host) || length(host) > 253 ||
        !match(host, /^([a-z0-9_-]{1,63}\.)+[a-z0-9_-]{1,63}$/)) return;
    let ip = row.address, e = entries[ip];
    if (!e) {
        if (row.ttl == 0 || count >= max_ips) return;
        e = entries[ip] = {names:{}, extra:0}; count++;
    }
    for (let name, expires in e.names) if (expires <= now) delete e.names[name];
    if (row.ttl == 0) { delete e.names[host]; return; }
    let until = now + min(row.ttl, max_age);
    if (e.names[host] || length(keys(e.names)) < max_names) e.names[host] = until;
    else e.extra = max(e.extra, until);
}

function hint(ip, now) {
    let e = entries[ip];
    if (!e) return null;
    let names = [];
    for (let name, until in e.names) if (until > now) push(names, name);
    let more = e.extra > now;
    return length(names) || more ? {names:sort(names), shared:more || length(names)>1} : null;
}

uloop.init();
const conn = ubus.connect();
if (!conn) exit(1);
const sub = conn.subscriber((event) => {
    if (event.type == 'dns_result') cacheAnswer(event.data, clock(true)[0]);
    // Acknowledge without any replacement address. dnsmasq keeps its original answer.
    return 0;
}, () => { listening = false; });
if (!sub) exit(1);
const api = conn.publish('devnet.names', {
    lookup: {args:{ips:[]}, call:(req) => {
        const now = clock(true)[0], result = {};
        idle_after = now + idle_seconds;
        if (!listening) listening = !!sub.subscribe('dnsmasq.dns');
        for (let ip in slice(req.args.ips || [], 0, max_ips)) {
            if (type(ip) != 'string') continue;
            let found = hint(ip, now);
            if (found) result[ip] = found;
        }
        return {available:listening, hints:result};
    }}
});
if (!api) exit(1);
const timer = uloop.timer(5000, function() {
    let now = clock(true)[0];
    if (now >= idle_after) {
        if (listening) { sub.unsubscribe('dnsmasq.dns'); listening=false; }
        if (count) {entries={}; count=0;}
    } else {
        for (let ip in keys(entries)) if (!hint(ip,now)) { delete entries[ip]; count--; }
    }
    this.set(5000);
});
uloop.run();
