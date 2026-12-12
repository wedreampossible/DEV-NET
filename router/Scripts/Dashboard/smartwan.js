'use strict';
'require view';
'require rpc';
'require poll';
'require request';

const status = rpc.declare({ object: 'wilko.dashboard', method: 'status', expect: { '': {} } });
function action(method) {
    return rpc.declare({ object: 'wilko.dashboard', method: method, expect: { '': {} } });
}
const setShare = [action('sharing_off'), action('sharing_on')];
const setCell = [action('cellular_off'), action('cellular_on')];
const speedStatus = rpc.declare({object: 'wilko.speed', method: 'status', expect: {'': {}}});
const startSpeed = rpc.declare({object: 'wilko.speed', method: 'start', expect: {'': {}}});

const startComparison = rpc.declare({object: 'wilko.speed', method: 'compare', expect: {'': {}}});

const startLarge = rpc.declare({object:'wilko.speed', method:'large', expect:{'':{}}});

const policyStatus = rpc.declare({object:'wilko.uplinks',method:'status',expect:{'':{}}});
const setPolicy = rpc.declare({object:'wilko.uplinks',method:'set',params:['mode','percent','home','usb'],expect:{'':{}}});

const usageStatus = rpc.declare({object:'wilko.usage', method:'status', expect:{'':{}}});

function bindUsage(el) {
    const quantities = ['rx','tx','total'];
    function format(bytes) {
        const units = ['B','KiB','MiB','GiB','TiB','PiB'];
        let unit = 0, value = bytes;
        while (value >= 1024 && unit < units.length - 1) { value /= 1024; unit++; }
        return value.toLocaleString(undefined, { maximumFractionDigits: unit ? 2 : 0 }) + ' ' + units[unit];
    }
    async function refresh() {
        try {
            const {now, meter} = await usageStatus();
            const bytes = [meter.usage.rx, meter.usage.tx, meter.usage.rx + meter.usage.tx];
            if (!bytes.every(v => Number.isSafeInteger(v) && v >= 0) ||
                !Number.isFinite(now) || !meter.updated || !meter.since) throw new Error();
            quantities.forEach((key, i) => {
                const field = el('usage-' + key);
                field.textContent = format(bytes[i]);
                field.title = bytes[i].toLocaleString() + ' bytes';
            });
            const age = now - meter.updated;
            const state = age < 0 || age > 20 ? 'Last known reading' :
                (meter.present ? 'Phone plugged in' : 'No Phone Plugged In');
            el('usage-window').textContent = state + ' · Since ' + new Date(meter.since * 1000).toLocaleString() +
                (meter.gap ? ' · Partial total after a counter gap.' : '');
        } catch (_) {
            el('usage-window').textContent = 'Meter unavailable.';
        }
    }
    refresh();
    poll.add(() => (document.hidden || el('network').hidden) ? Promise.resolve() : refresh(), 5);
}

function bindUplinks(el,allowed,onMode) {
    const h=el('en-home'), u=el('en-usb'), mode=el('policy-mode'), pct=el('policy-percent');
    const button=el('policy-save'), msg=el('policy-message');
    let saved=null, editing=false, busy=false, seq=0;
    function controls() {
        const manual=mode.value==='manual' && h.checked && u.checked;
        el('policy-manual').hidden=!manual;
        el('policy-ratio').textContent=pct.value+'% Wi-Fi Repeater / '+(100-Number(pct.value))+'% USB Phone Tethering';
        const locked=!allowed||busy||!saved;
        h.disabled=u.disabled=mode.disabled=locked;
        pct.disabled=locked||!manual;
        button.hidden=!editing;
        button.disabled=locked||!editing;
    }
    function changed() {
        if (!saved) return;
        editing=h.checked!==saved.home||u.checked!==saved.usb||mode.value!==saved.mode||Number(pct.value)!==saved.percent;
        msg.textContent=!editing?'':!h.checked&&!u.checked?'Applying this pauses Internet for LAN devices.':'Apply to use these settings.';
        controls();
    }
    for (const input of [h,u,mode,pct]) input.addEventListener('input',changed);
    async function refresh() {
        const id=++seq;
        try {
            const data=await policyStatus();
            if (id!==seq) return;
            if(!data.ok||!data.settings||!Array.isArray(data.effective)) throw new Error();
            saved=data.settings;
            onMode(saved.mode, data.effective);
            if (!editing && !busy) {
                h.checked=saved.home; u.checked=saved.usb; mode.value=saved.mode; pct.value=saved.percent;
            }
            for (const [i,name] of ['home','usb'].entries())
                el('link-'+name).textContent=data.connected[i]?'Connected':(name==='usb'?'No Phone Plugged In':'Not Connected');
            el('policy-live').textContent='';
        } catch (_) {
            if(id!==seq)return;
            saved=null;onMode(null);el('policy-live').textContent='Uplink status unavailable.';
        }
        controls();
    }
    button.addEventListener('click',async()=>{
        if(!editing||!saved||busy||!allowed)return;
        busy=true;++seq;controls();
        try {
            const r=await setPolicy(mode.value,Number(pct.value),h.checked,u.checked);
            if(!r.ok)throw new Error(r.error||'Could not apply settings');
            editing=false;msg.textContent='Saved. The active split updates after the next link check.';
        } catch(e){msg.textContent=e.message||'Could not apply settings.';}
        finally {busy=false;await refresh();}
    });
    refresh();
    poll.add(()=>(document.hidden || el('network').hidden)||busy?Promise.resolve():refresh(),5);
}

// Match the router download's server, concurrency, aggregate warmup and timed bytes.
async function directDownload() {
    const mib = 1024 * 1024, end = 36 * mib;
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 35000);
    let received = 0, start = null, finish = null;
    async function stream(i) {
        const url = new URL('https://la.speedtest.clouvider.net/backend/garbage.php');
        url.search = new URLSearchParams({ ckSize: '36', cors: 'true', nonce: Date.now() + '-' + i });
        const response = await fetch(url, { signal: controller.signal, cache: 'no-store',
            credentials: 'omit', referrerPolicy: 'no-referrer' });
        if (!response.ok || !response.body) throw new Error('Download server unavailable');
        const reader = response.body.getReader();
        while (finish === null) {
            const chunk = await reader.read();
            if (chunk.done) break;
            received += chunk.value.byteLength;
            if (start === null && received >= 4 * mib) start = performance.now();
            if (finish === null && received >= end) {
                finish = performance.now();
                controller.abort();
            }
        }
    }
    try {
        await Promise.all([0, 1, 2, 3].map(i => stream(i).catch(e => {
            if (finish === null) { controller.abort(); throw e; }
        })));
        if (start === null || finish === null || finish <= start) throw new Error('Incomplete download');
        return 32 * mib * 8 / (finish - start) / 1000;
    } finally {
        clearTimeout(timer);
        controller.abort();
    }
}

function showComparison(el, run, running) {
    const percent = run.homePercent;
    el('tested-split').textContent = Number.isInteger(percent) ? 'Tested '+percent + '/' + (100-percent) : '—';
    const delta = [];
    for (const [dir, label] of [['down','download'], ['up','upload']]) {
        const fixed = run.fixed?.[dir], auto = run.auto?.[dir];
        for (const [arm,rate] of [['fixed',fixed],['auto',auto]])
            el(arm+'-'+dir).textContent = Number.isFinite(rate) && rate>0 ? rate.toFixed(1) : '—';
        if (fixed>0 && auto>0) {
            const change = 100*(auto/fixed-1);
            const sign = change < 0 ? '−' : '+';
            delta.push((Math.abs(change)<0.05 ? '0.0' : sign+Math.abs(change).toFixed(1))+'% '+label);
        }
    }
    el('compare-delta').textContent = delta.length ? 'Automatic vs. fixed: '+delta.join(' · ') : '';
    let message = 'Run a comparison to capture the current automatic split.';
    if (running) message = (run.phase || 'Starting')+'…';
    else if (run.finished) message = 'Last comparison · '+new Date(run.finished*1000).toLocaleString();
    else if (run.phase) message = 'Comparison interrupted. Run again.';
    el('compare-info').textContent = [message,run.note].filter(Boolean).join(' · ');
}

const largeArms = ['auto','fixed','usb'];

// Average the time to each byte milestone across the repeats for that arm.
// Until a repeat finishes, keep the completed curve for that mode.
function largeCurves(runs) {
    return largeArms.map(arm => {
        const available = runs.filter(r => r.arm === arm && r.elapsedMs?.length);
        const complete = available.filter(r => r.elapsedMs.length === 49);
        const samples = complete.length ? complete : available;
        const count = Math.max(0, ...samples.map(r => r.elapsedMs.length));
        return Array.from({length:count}, (_, i) => {
            const times = samples.map(r => r.elapsedMs[i]).filter(Number.isFinite);
            return times.reduce((a,b) => a+b,0) / times.length / 1000;
        });
    });
}

function drawLargePlot(host, curves) {
    const svgNS = 'http://www.w3.org/2000/svg';
    function make(tag, attrs, label) {
        const node = document.createElementNS(svgNS, tag);
        for (const [name,value] of Object.entries(attrs)) node.setAttribute(name, String(value));
        if (label) node.textContent = label;
        return node;
    }
    const svg = make('svg', {viewBox:'0 0 366 183', role:'img',
        'aria-label':'MiB downloaded over elapsed seconds for automatic, fixed 50/50 and OnePlus alone'});
    const left=34, right=353, top=23, bottom=145;
    const last = Math.max(1, ...curves.flat());
    const scale = 10**Math.floor(Math.log10(last / 4));
    const step = ([1,2,2.5,5,10].find(n => n*scale >= last/4) || 10)*scale;
    const max = Math.ceil(last/step)*step;
    const x = seconds => left+(right-left)*seconds/max;
    const y = mib => bottom-(bottom-top)*mib/192;
    svg.append(make('text',{x:left,y:13},'Downloaded (MiB)'));
    for (const bytes of [0,64,128,192]) {
        svg.append(make('line',{x1:left,x2:right,y1:y(bytes),y2:y(bytes)}),
            make('text',{x:left-5,y:y(bytes)+4,'text-anchor':'end'},String(bytes)));
    }
    for (let t=0;t<=max+step/100;t+=step) {
        svg.append(make('line',{x1:x(t),x2:x(t),y1:top,y2:bottom}),
            make('text',{x:x(t),y:161,'text-anchor':'middle'},String(+t.toFixed(2))));
    }
    svg.append(make('text',{x:(left+right)/2,y:180,'text-anchor':'middle'},'Elapsed seconds'));
    curves.forEach((times,i) => {
        if (times.length < 2) return;
        const points = times.map((s,j) => x(s).toFixed(2)+','+y(j*4).toFixed(2)).join(' ');
        svg.append(make('polyline',{points, fill:'none', stroke:'currentColor','stroke-width':2.8,
            'class':'sw-'+largeArms[i], 'stroke-linecap':'round','stroke-dasharray':['none','7 4','1 5'][i]}));
    });
    host.replaceChildren(svg);
}

function showLarge(el, saved, current, running) {
    const live = running && current.runs?.some(r => r.elapsedMs?.length > 1);
    const test = live ? current : saved;
    const runs = test.runs || [];
    const elapsed = current.runs?.at(-1)?.elapsedMs;
    const progress = elapsed?.length ? ' · '+(elapsed.length-1)*4+' / 192 MiB' : '';
    const phase = (current.phase || 'Starting')+progress;
    const message = running ? phase+'…' : current.note ? 'Test stopped · '+current.note :
        current.phase && !current.finished ? 'Test interrupted. You can run it again.' :
        runs.length ? '' : 'Run the test to see the three downloads here.';
    el('large-status').textContent = message;
    el('large-results').hidden = !runs.length;
    if (!runs.length) return;
    const source = test.source==='wired-laptop' ? 'Wired laptop' : 'Router';
    el('large-source').textContent = (live ? 'Live' : 'Last completed test')+' · '+source+' · '+
        new Date((test.finished || test.started)*1000).toLocaleString();
    const curves = largeCurves(runs);
    drawLargePlot(el('large-plot'),curves);
    largeArms.forEach(arm => {
        const full = runs.filter(r => r.arm===arm && r.elapsedMs?.length===49);
        const seconds = full.reduce((sum,r) => sum+r.elapsedMs[48],0)/full.length/1000;
        el('large-'+arm+'-rate').textContent = seconds>0 ? (192*1048576*8/seconds/1e6).toFixed(1) : '—';
        el('large-'+arm+'-time').textContent = seconds>0 ? seconds.toFixed(2)+' s' : '—';
    });
    const allocations = runs.filter(r => r.arm==='auto').map(r => r.home+'/'+(test.streams-r.home));
    const split = 'Automatic target '+test.homePercent+'% home / '+(100-test.homePercent)+'% USB. ';
    el('large-split').textContent = split + (allocations.length ? 'Home/USB connections in the automatic runs: '+allocations.join(', ')+'. ' : '')+
        (test.homePercent===50 ? 'Both split modes used the same weights. ' : '')+
        'Each split averages two downloads. OnePlus alone runs once.';
}

function bindSpeedTest(el, allowed) {
    const button = el('speed-run'), compare = el('compare-run'), info = el('speed-info');
    const large = el('large-run');
    let largeReady = false, lastGraph = '';
    const names = {home: 'Wi-Fi Repeater', usb: 'USB Phone Tethering', both: 'Both · fixed 50/50'};
    const directButton = el('direct-run'), directInfo = el('direct-info');
    const remotePhone = location.host === '203.0.113.10:8443';
    el('phone-speed').hidden = !remotePhone;
    let active = false, starting = false, directRunning = false, requestId = 0;
    let comparable = false;
    directButton.disabled = true;
    directButton.addEventListener('click', async () => {
        if (!remotePhone || !allowed || active || starting || directRunning) return;
        directRunning = true;
        directButton.disabled = button.disabled = compare.disabled = large.disabled = true;
        directInfo.textContent = 'Testing this device against the Los Angeles server…';
        try {
            const rate = await directDownload();
            directInfo.textContent = 'This device · ' + rate.toFixed(1) + ' Mbps down';
        } catch (_) {
            directInfo.textContent = 'Test incomplete. Check mobile data and try again.';
        } finally {
            directRunning = false;
            await refresh();
        }
    });
    async function refresh() {
        const id = ++requestId;
        try {
            const state = await speedStatus();
            if (id !== requestId) return;
            if (typeof state.running !== 'boolean' || !state.result) throw new Error();
            const run = state.result;
            active = state.running;
            const comparing = active && state.job==='compare';
            const testing = active && state.job==='start';
            const downloading = active && state.job==='large';
            const graphKey = JSON.stringify([downloading,state.large,state.largeCurrent]);
            if (graphKey !== lastGraph) {
                showLarge(el, state.large || {}, state.largeCurrent || {}, downloading);
                lastGraph = graphKey;
            }
            large.textContent = downloading ? 'Downloading…' : 'Run large download test';
            showComparison(el, state.comparison || {}, comparing);
            compare.textContent = comparing ? 'Comparing…' : 'Compare splits';
            const notes = [];
            for (const [mode, name] of Object.entries(names)) {
                const row = run.rows?.[mode] || {};
                for (const dir of ['down', 'up']) {
                    const rate = row[dir];
                    el(mode + '-' + dir).textContent = Number.isFinite(rate) && rate > 0 ? rate.toFixed(1) : '—';
                }
                if (row.note) notes.push(name + ' · ' + row.note);
            }
            let summary = testing ? (run.phase || 'Starting') + '…' : '';
            if (!testing && run.finished) summary = 'Last test · ' + new Date(run.finished * 1000).toLocaleString();
            else if (!testing && run.phase) summary = 'Test interrupted. Run again.';
            info.textContent = [summary, ...notes].filter(Boolean).join(' • ');
            button.textContent = testing ? 'Testing…' : 'Run speed test';
            button.disabled = directButton.disabled = active || starting || directRunning || !allowed;
            compare.disabled = button.disabled || !comparable;
            large.disabled = button.disabled || !largeReady;
        } catch (_) {
            if (id !== requestId) return;
            info.textContent = 'Speed test status unavailable. Reconnect to the dashboard.';
            compare.disabled = large.disabled = button.disabled = directButton.disabled = true;
        }
    }
    async function start(which) {
        if (active || starting || directRunning || !allowed || (which===large && !largeReady) || (which===compare && !comparable)) return;
        starting = true; ++requestId; button.disabled = compare.disabled = large.disabled = directButton.disabled = true;
        which.textContent = 'Starting…';
        try {
            const reply = await (which === large ? startLarge : which === compare ? startComparison : startSpeed)();
            if (!reply.ok) throw new Error();
            active = true;
        } catch (_) {
            (which === large ? el('large-status') : which === compare ? el('compare-info') : info).textContent = 'Start could not be confirmed. Checking the router…';
        } finally {
            starting = false;
            await refresh();
        }
    }
    button.addEventListener('click', () => start(button));
    large.addEventListener('click', () => start(large));
    compare.addEventListener('click', () => start(compare));
    refresh();
    poll.add(() => (document.hidden || el('network').hidden) || starting ? Promise.resolve() : refresh(), 3);
    return function updateSplit(mode, effective) {
        const [home, usb] = effective || [];
        const dual = Number.isInteger(home) && Number.isInteger(usb) && home > 0 && usb > 0 && home + usb === 100;
        largeReady = mode === 'auto' && dual;
        comparable = largeReady && home !== 50;
        let message = 'Waiting for uplink status.';
        if (mode === 'manual') message = 'Select Automatic in Adjust balance to compare splits.';
        if (mode === 'auto') message = !dual ? 'Both uplinks must be active.' :
            home === 50 ? 'Current automatic split is already 50/50.' :
            'Current automatic split · '+home+'% Wi-Fi Repeater / '+usb+'% USB Phone Tethering';
        el('current-split').textContent = message;
        el('large-ready').textContent = largeReady ? 'Keep Wi-Fi off on the tethered OnePlus. Use Tailscale to view the graph over cellular.' : message;
        large.disabled = button.disabled || !largeReady;
        compare.disabled = button.disabled || !comparable;
    };
}

function bindAdminMenu() {
    const menu = document.querySelector('header #topmenu');
    if (!menu || document.getElementById('sw-admin-toggle')) return;
    const button = E('button', { id:'sw-admin-toggle', type:'button',
        'aria-controls':menu.id, 'aria-expanded':'false' }, 'Router admin');
    menu.before(button);
    button.addEventListener('click', () => {
        button.setAttribute('aria-expanded', String(button.getAttribute('aria-expanded') !== 'true'));
    });
    menu.parentElement.addEventListener('keydown', event => {
        if (event.key === 'Escape' && button.offsetWidth && button.getAttribute('aria-expanded') === 'true') {
            button.setAttribute('aria-expanded', 'false');
            button.focus();
        }
    });
}

function bindShareAddress(el) {
    const field = el('address'), feedback = el('copy-feedback');
    // The local and Tailscale dashboards each share their hostname with SMB.
    field.value = 'smb://' + location.hostname + '/WILKO';
    el('copy-address').addEventListener('click', async () => {
        try {
            await navigator.clipboard.writeText(field.value);
            field.hidden = true;
            feedback.textContent = 'Copied for File Manager.';
        } catch (_) {
            field.hidden = false;
            field.focus();
            field.select();
            feedback.textContent = 'Copy the selected address.';
        }
    });
}

const errors = {
    busy: 'Another change is in progress. Try again.',
    storage: 'Cannot start sharing. Check the shared drive and router firewall.',
    sharing: 'The SMB service did not reach the requested state.',
    paused: 'Cellular SMB is blocked. Check the Tailscale service before turning it on again.',
    cellular: 'Could not apply the cellular access block. Check the router before relying on it.',
    policy: 'Cellular access could not be enabled. Check Tailscale enrollment and the access rules for your devices.'
};

return view.extend({
    handleSave: null, handleSaveApply: null, handleReset: null,
    load: function() {
        return request.get(L.resource('wilko-dashboard/panel.html') + '?v=media2').then(function(r) {
            if (!r.ok) throw new Error('Could not load the SmartWAN dashboard.');
            return r.text();
        });
    },
    render: function(template) {
        const host = E('div');
        // Trusted static markup installed with the view. Live fields use textContent.
        host.innerHTML = template;
        host.prepend(E('link', { rel: 'stylesheet', href: L.resource('wilko-dashboard/panel.css') + '?v=media2' }));
        const el = id => host.querySelector('#sw-' + id);
        function openNetwork() {
            const share = el('share'), vpn = el('vpn'), note = el('note');
            let busy = false, pending = 0, snapshot = null;
            const allowed = !!L.hasViewPermission();
            const updateComparisonSplit = bindSpeedTest(el, allowed);
            rpc.list('wilko.usage').then(objects => {
                if (objects && objects['wilko.usage']) bindUsage(el);
                else el('usage-window').closest('section').hidden = true;
            }).catch(() => { el('usage-window').closest('section').hidden = true; });
            L.require('wilko.traffic').then(module => module.mount(host)).catch(error => console.warn('Traffic timeline unavailable', error));
            bindAdminMenu();
            bindShareAddress(el);
            let policyMode = null;
            bindUplinks(el, allowed, (mode, effective) => {
                updateComparisonSplit(mode, effective);
                policyMode = mode;
                if (snapshot) drawMode(snapshot);
            });
            const set = (id, value) => { el(id).textContent = value; };
            function drawMode(s) {
                const balanced = {auto:'Automatic balancing', manual:'Manual balancing'};
                const repTitle = s && s.repeaterSsid ? 'Wi-Fi Repeater · Connected to ' + s.repeaterSsid : 'Wi-Fi Repeater active';
                const wanTitle = s && s.wanConnected ? 'Ethernet (WAN Port) · Connected' : repTitle;
                const labels = {balanced:balanced[policyMode] || 'Balancing connections',
                    wan: 'Ethernet (WAN Port) · Connected',
                    home: s && s.wanConnected ? wanTitle : repTitle,
                    usb:'USB Phone Tethering active',
                    modem:'LTE / 5G Cellular Modem active',
                    offline:'Cable Unplugged — Ready for Spectrum Router',
                    unknown:'Checking connections'};
                set('mode', labels[s.mode] || 'Checking connections');
            }
            function draw(s) {
                if (!s || typeof s.sharing !== 'boolean' || !['on','off','unavailable'].includes(s.cellular)) {
                    throw new Error('Invalid router status');
                }
                snapshot = s;
                drawMode(s);
                if (el('home-label')) {
                    el('home-label').textContent = s.repeaterSsid ? ('Wi-Fi Repeater (' + s.repeaterSsid + ')') : 'Wi-Fi Repeater';
                }
                if (el('conn-wan')) {
                    el('conn-wan').textContent = s.wanConnected ? ('Connected · ' + (s.wanSpeed || '1 Gbps')) : 'Cable Unplugged — Ready for Spectrum Router';
                }
                if (el('conn-repeater')) {
                    el('conn-repeater').textContent = s.repeaterConnected
                        ? ('Connected to ' + (s.repeaterSsid || 'Upstream Wi-Fi'))
                        : 'Not Connected to Upstream Wi-Fi';
                }
                if (el('conn-usb')) {
                    el('conn-usb').textContent = s.usbConnected ? 'Connected' : 'No Phone Plugged In';
                }
                if (el('conn-modem')) {
                    el('conn-modem').textContent = s.modemConnected ? 'Connected' : 'No Cellular Modem Plugged In';
                }
                if (el('conn-wifi5')) {
                    el('conn-wifi5').textContent = s.wifi5gUp === false ? 'Off' : 'Broadcasting Live (5 GHz · 80 MHz Wi-Fi 6)';
                }
                if (el('conn-wifi2')) {
                    el('conn-wifi2').textContent = s.wifi2gUp === false ? 'Off' : 'Broadcasting Live (2.4 GHz)';
                }
                if (el('conn-lan')) {
                    el('conn-lan').textContent = (Number.isInteger(s.lanPortsUp) ? (s.lanPortsUp + ' Ethernet port(s) connected') : 'Active');
                }
                set('online', ({balanced:'2 in use',wan:'1 in use',home:'1 in use',usb:'1 in use',modem:'1 in use',offline:'Standby'})[s.mode] || 'Checking');
                el('online').dataset.active = String(['balanced','wan','home','usb','modem'].includes(s.mode));
                for (const key of ['home','usb']) {
                    const pct = s[key];
                    const valid = Number.isFinite(pct) && pct >= 0 && pct <= 100;
                    set(key, valid ? pct + '%' : '—');
                    el('bar-' + key).style.width = valid ? pct + '%' : '0%';
                }
                const cell = s.cellular === 'on';
                share.checked = s.sharing; vpn.checked = cell;
                share.disabled = busy || !allowed || (!s.sharing && s.nasKiB < 0);
                vpn.disabled = busy || !allowed;
                set('share-detail', s.sharing ? 'On · Local network' : (s.nasKiB < 0 ? 'Off · Shared drive unavailable' : 'Off · File sharing stopped'));
                set('vpn-detail', s.cellular === 'unavailable' ? 'Unavailable · Check Tailscale' : cell ?
                    (s.sharing ? 'On · Remote access enabled' : 'On · File sharing is off') : 'Off · Remote access closed');
                set('reach', !s.sharing ? 'Turn on file sharing to open the shared folder.' :
                    cell ? 'Local network and approved Tailscale devices can open the share.' :
                    'The share is available on the local network.');
                set('ram', Math.round(s.ramKiB/1024) + ' MiB'); set('zram', s.zramMiB + ' MiB');
                set('swap', s.sdSwap ? 'On' : 'Off');
                set('apps', s.appKiB < 0 ? 'Extroot unavailable' : (s.appKiB/1048576).toFixed(1) + ' GiB');
                set('nas', s.nasKiB < 0 ? 'Drive unavailable' : (s.nasKiB/1048576).toFixed(1) + ' GiB');
            }
            function unavailable() {
                snapshot = null; share.disabled = vpn.disabled = true;
                note.textContent = 'Router status unavailable. Refresh the page or sign in again.';
                el('online').dataset.active = 'false';
                el('bar-home').style.width = el('bar-usb').style.width = '0%';
                set('online','Unavailable'); set('mode','Status unavailable'); set('home','—'); set('usb','—');
                set('share-detail','State unavailable'); set('vpn-detail','State unavailable'); set('reach','Access state unavailable.');
                for (const id of ['ram','zram','apps','swap','nas']) set(id,'—');
            }
            async function refresh() {
                if (busy) return;
                const seq = ++pending;
                try {
                    const s = await status();
                    if (seq === pending && !busy) {
                        draw(s);
                        if (note.dataset.stale === 'yes') note.textContent = '';
                        delete note.dataset.stale;
                    }
                } catch (_) {
                    if (seq === pending && !busy) { unavailable(); note.dataset.stale = 'yes'; }
                }
            }
            async function change(kind, enabled) {
                if (busy || !allowed || !snapshot) return;
                ++pending; busy = true;
                draw(snapshot);
                note.textContent = 'Applying change…';
                let message = '';
                try {
                    const reply = await (kind === 'share' ? setShare : setCell)[Number(enabled)]();
                    if (reply.ok !== true) message = errors[reply.reason] || 'The router could not complete the change.';
                } catch (_) { message = 'The request failed. Check the current state below.'; }
                try {
                    const s = await status();
                    busy = false; draw(s);
                    note.textContent = message || (kind === 'share' ? 'File sharing updated.' : 'Cellular access updated.');
                } catch (_) { busy = false; unavailable(); note.dataset.stale = 'yes'; }
            }
            share.addEventListener('change', () => change('share', share.checked));
            if (location.host === '203.0.113.10:8443') {
                note.textContent = 'Turning off Tailscale disconnects this page. Reconnect on the router’s local network to turn it on again.';
            }
            vpn.addEventListener('change', () => change('vpn', vpn.checked));
            refresh();
            poll.add(() => (document.hidden || el('network').hidden) ? Promise.resolve() : refresh(), 20);
        }
        L.require('wilko.media').then(module => module.mount(host, openNetwork)).catch(error => {
            el('files').hidden = true;
            el('network').hidden = false;
            openNetwork();
            console.warn('Files panel unavailable', error);
        });
        return host;
    }
});
