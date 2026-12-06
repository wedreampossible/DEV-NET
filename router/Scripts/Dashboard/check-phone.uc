// Validate every grant covering this router against the enrolled devices and services.
'use strict';
import { readfile } from 'fs';
let status=json(readfile(ARGV[0])), prefs=json(readfile(ARGV[1])), map=json(readfile(ARGV[2]));
let phone='100.118.6.33', router='100.110.245.99';
if (status.BackendState!='Running' || status.Self?.HostName!='wilko-smartwan' ||
    index(status.TailscaleIPs || [],router)<0 || prefs.RunSSH || prefs.NetfilterMode!==0 ||
    length(prefs.AdvertiseRoutes || [])) exit(1);
let enrollment=readfile(ARGV[4] || '/etc/wilko-smb/dashboard-laptop.json');
let pc=enrollment ? json(enrollment) : null;
let guestFile=readfile(ARGV[5] || '/etc/wilko-smb/studio-phone.json');
let guest=guestFile ? json(guestFile) : null;
let tabletFile=readfile(ARGV[6] || '/etc/wilko-smb/dashboard-tablet.json');
let tab=tabletFile ? json(tabletFile) : null, tablet=null, tabletPorts={};
let mediaFile=readfile(ARGV[7] || '/etc/wilko-smb/media-phone.json');
let media=mediaFile ? json(mediaFile) : null, mediaPhone=null, mediaWeb=false, mediaLibrary=false;
let adminFile=readfile(ARGV[8] || '/etc/devnet-oneplus-ssh/enrollment.json');
let admin=adminFile ? json(adminFile) : null, adminPeer=false, adminSSH=false;
let peers=0, laptop=null, studioPhone=null;
for (let k in status.Peer || {}) {
    let p=status.Peer[k];
    if (media && media.id && media.login && p.ID===media.id && lc(p.OS)=='android' &&
        p.UserID===status.Self.UserID && !p.ShareeNode &&
        lc(status.User?.[sprintf('%s', p.UserID)]?.LoginName || '')===media.login &&
        index(p.TailscaleIPs || [],media.ip)>=0 && index([phone,router,pc?.ip,guest?.ip,tab?.ip],media.ip)<0)
        mediaPhone=media.ip;
    if(tab && tab.id===p.ID && p.HostName=='Galaxy Tab S8 Ultra 5G' && lc(p.OS)=='android' &&
        p.UserID===status.Self.UserID && !p.ShareeNode && lc(status.User?.[p.UserID]?.LoginName || '')===tab.login &&
        index(p.TailscaleIPs || [],tab.ip)>=0 && index([phone,router,pc?.ip,guest?.ip],tab.ip)<0) tablet=tab.ip;
    if (pc && p.ID===pc.id && p.HostName=='wilko-pc' && lc(p.OS)=='linux' &&
        index(p.TailscaleIPs || [],pc.ip)>=0 && pc.ip!=phone && pc.ip!=router)
        laptop=pc.ip;
    if (index(p.TailscaleIPs || [],phone)>=0 && p.HostName=='OnePlus 15' && lc(p.OS)=='android') {
        peers++;
        if (admin?.ip===phone && admin.id && p.ID===admin.id && admin.login &&
            p.UserID===status.Self.UserID && !p.ShareeNode &&
            lc(status.User?.[sprintf('%s',p.UserID)]?.LoginName || '')===admin.login) adminPeer=true;
    }
    // A shared tailnet hides the peer's host name and OS. The control plane
    // still supplies its stable device ID, authenticated account and addresses.
    if (guest && guest.id && guest.login && p.ID===guest.id && p.ShareeNode===true &&
        p.UserID!=status.Self.UserID &&
        lc(status.User?.[sprintf('%s', p.UserID)]?.LoginName || '')===lc(guest.login) &&
        index(p.TailscaleIPs || [],guest.ip)>=0 && guest.ip!=phone &&
        guest.ip!=router && guest.ip!=pc?.ip) studioPhone=guest.ip;
}
if (peers!=1 || type(map.PacketFilter)!='array') exit(1);
function contains(cidr,addr) {
    if (type(cidr)!='string') exit(1);
    let parts=split(cidr,'/'), a=iptoarr(parts[0]), b=iptoarr(addr);
    if (!a || !b || length(parts)>2) exit(1);
    let bits=length(parts)==1 ? length(a)*8 : int(parts[1]);
    if (length(parts)==2 && (!match(parts[1],/^[0-9]+$/) || bits>length(a)*8)) exit(1);
    if (length(a)!=length(b)) return false;
    for (let i=0;bits>0;i++) {
        let take=bits>8 ? 8 : bits;
        if ((a[i]>>(8-take))!=(b[i]>>(8-take))) return false;
        bits-=take;
    }
    return true;
}
function local(net) {
    for (let addr in status.TailscaleIPs) if (contains(net,addr)) return true;
    return false;
}
let smb=false, dashboard=false, laptopDashboard=false, laptopSMB=false, studioSMB=false, studioAdmin=false;
for (let r in map.PacketFilter) {
    for (let c in r.Caps || []) {
        if (!local(c.Dst)) continue;
        // Funnel authorizes its relays through a peer capability, without granting a TCP port.
        if (c.Cap != 'https://tailscale.com/cap/ingress' || length(c.Values || []) ||
            length(r.Dsts || []) || length(r.SrcCaps || []) ||
            !exists(map.SelfNode?.CapMap || {}, 'funnel')) exit(1);
        let parts=split(c.Dst,'/'), ip=iptoarr(parts[0]);
        if (index(status.TailscaleIPs,parts[0])<0 || length(parts)!=2 || int(parts[1])!=length(ip)*8) exit(1);
        for (let src in r.Srcs || []) {
            let bits=split(src,'/'), addr=iptoarr(bits[0]);
            if (!addr || length(bits)!=2 || int(bits[1])!=length(addr)*8) exit(1);
        }
    }
    for (let d in r.Dsts || []) {
        if (!local(d.Net)) continue;
        if ((d.Net!=router+'/32' && d.Net!=router) || !length(r.Srcs || []) ||
            length(r.SrcCaps || []) || length(r.IPProto || [])!=1 || r.IPProto[0]!==6 ||
            d.Ports?.First!==d.Ports?.Last || index([445,8443,2222,2223,10000],d.Ports.First)<0) exit(1);
        for (let src in r.Srcs) {
            if (d.Ports.First===2223) {
                if (!adminPeer || (src!=phone && src!=phone+'/32')) exit(1);
                adminSSH=true;
                continue;
            }
            if (mediaPhone && (src==mediaPhone || src==mediaPhone+'/32')) {
                if (d.Ports.First===8443) mediaWeb=true;
                else if (d.Ports.First===10000) mediaLibrary=true;
                else exit(1);
                continue;
            }
            if (d.Ports.First===10000) exit(1);
            if (tablet && (src==tablet || src==tablet+'/32')) {
                tabletPorts[d.Ports.First]=true;
            } else if (d.Ports.First===2222) exit(1);
            else if (src==phone || src==phone+'/32') {
                if (d.Ports.First===445) smb=true; else dashboard=true;
            } else if (laptop && (src==laptop || src==laptop+'/32')) {
                if (d.Ports.First===8443) laptopDashboard=true;
                else if (pc.smb===true && d.Ports.First===445) laptopSMB=true;
                else exit(1);
            } else if (studioPhone && (src==studioPhone || src==studioPhone+'/32')) {
                if (d.Ports.First===445) studioSMB=true;
                else if (d.Ports.First===8443 && guest.dashboard===true) studioAdmin=true;
                else exit(1);
            } else exit(1);
        }
    }
}
exit(smb && (ARGV[3]!='tablet' || (tabletPorts[445] && tabletPorts[8443] && tabletPorts[2222])) && (ARGV[3]!='dashboard' || dashboard) &&
    (ARGV[3]!='media-phone' || (mediaWeb && mediaLibrary)) && (ARGV[3]!='oneplus-ssh' || adminSSH) &&
    (ARGV[3]!='studio' || studioSMB) && (ARGV[3]!='studio-admin' || (studioAdmin && studioSMB)) &&
    (ARGV[3]!='laptop' || (dashboard && laptopDashboard)) &&
    (ARGV[3]!='laptop-smb' || (dashboard && laptopDashboard && laptopSMB)) ? 0 : 1);
