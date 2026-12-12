'use strict';
'require baseclass';
'require fs';
'require uci';
'require network';
'require ui';

function progressbar(value, max) {
	const vn = parseInt(value) || 0;
	const mn = parseInt(max) || 100;
	const pc = Math.floor((100 / mn) * vn);
	return E('div', {
		'class': 'cbi-progressbar',
		'title': '%s / %s (%d%%)'.format(vn, mn, pc)
	}, E('div', { 'style': 'width:%.2f%%'.format(pc) }));
}

function renderConnectionCard(cfg) {
	const details = [];
	details.push(_('Status'), E('strong', {
		'style': cfg.connected ? 'color:#15803d' : 'color:#92400e'
	}, [cfg.statusText]));

	if (cfg.addrs && cfg.addrs.length)
		details.push(_('IPv4 Address'), cfg.addrs.join(', '));
	if (cfg.gateway && cfg.gateway !== '0.0.0.0')
		details.push(_('Gateway'), cfg.gateway);
	if (cfg.dns && cfg.dns.length)
		details.push(_('DNS Servers'), cfg.dns.join(', '));
	if (cfg.signalText)
		details.push(_('Wi-Fi Signal'), cfg.signalText);
	if (cfg.uptime > 0)
		details.push(_('Connected For'), '%t'.format(cfg.uptime));
	if (cfg.extraNote)
		details.push(_('Routing Priority'), cfg.extraNote);

	return E('div', { 'class': 'ifacebox', 'style': 'min-width:250px;flex:1 1 260px' }, [
		E('div', {
			'class': 'ifacebox-head ' + (cfg.connected ? 'active' : ''),
			'style': 'padding:.55em .8em;display:flex;justify-content:space-between;align-items:center;gap:.5em'
		}, [
			E('strong', {}, [cfg.title]),
			E('small', { 'style': 'opacity:.68;font-weight:400', 'title': 'Technical interface ID' }, ['(' + cfg.rawId + ')'])
		]),
		E('div', { 'class': 'ifacebox-body left', 'style': 'padding:.65em .8em;white-space:normal;overflow-wrap:anywhere' }, [
			E('div', { 'style': 'font-size:86%;opacity:.8;margin-bottom:.5em' }, [cfg.description]),
			L.itemlist(E('span'), details)
		])
	]);
}

return baseclass.extend({
	title: _('Internet Uplinks & Local Network Connections'),

	load() {
		return Promise.all([
			fs.trimmed('/proc/sys/net/netfilter/nf_conntrack_count'),
			fs.trimmed('/proc/sys/net/netfilter/nf_conntrack_max'),
			network.getNetworks(),
			network.getWifiNetworks(),
			network.getDevices(),
			uci.load('network'),
			uci.load('wireless')
		]);
	},

	render([ct_count, ct_max, nets, wifis, devs]) {
		const netByName = {};
		(nets || []).forEach(n => { netByName[n.getName()] = n; });
		const devByName = {};
		(devs || []).forEach(d => { devByName[d.getName()] = d; });

		// 1. Ethernet (WAN Port)
		const wanNet = netByName['wan'];
		const wanDev = devByName['wan'] || (wanNet ? wanNet.getL3Device() : null);
		const wanCarrier = wanDev ? !!wanDev.getCarrier() : false;
		const wanSpeed = wanDev ? wanDev.getSpeed() : 0;
		const wanAddrs = wanNet ? (wanNet.getIPAddrs() || []) : [];
		const wanConnected = wanCarrier && wanAddrs.length > 0;
		const wanSpeedText = wanSpeed >= 1000 ? '1 Gbps' : (wanSpeed > 0 ? (wanSpeed + ' Mbps') : '1 Gbps');
		const wanMetric = uci.get('network', 'wan', 'metric') || '10';

		// 2. Wi-Fi Repeater
		const wwanNet = netByName['wwan'];
		let staWifi = null;
		(wifis || []).forEach(w => {
			const mode = String(w.getMode ? w.getMode() : (uci.get('wireless', w.sid, 'mode') || ''));
			if (mode === 'sta' || mode.toLowerCase().includes('client')) {
				staWifi = w;
			}
		});
		const staSsid = (staWifi && (staWifi.getActiveSSID() || staWifi.getSSID())) || uci.get('wireless', 'wwan_sta', 'ssid') || '';
		const wwanAddrs = wwanNet ? (wwanNet.getIPAddrs() || []) : [];
		const staAssoc = staWifi ? (staWifi.getBSSID() && staWifi.getBSSID() !== Array(6).fill('00').join(':')) : false;
		const repConnected = wwanAddrs.length > 0 || (staAssoc && !!staSsid);
		const staIfname = (staWifi && staWifi.getIfname()) || (wwanNet && wwanNet.getL3Device() && wwanNet.getL3Device().getName()) || 'wwan';
		const staSig = (staWifi && staWifi.getSignal()) ? ('%d dBm (%d%%)'.format(staWifi.getSignal(), staWifi.getSignalPercent())) : null;

		// 3. USB Phone Tethering
		const usbNet = netByName['tethering'] || netByName['usb'] || netByName['wwan_usb'];
		const usbDev = devByName['usb0'] || devByName['rndis0'] || devByName['ipheth0'] || devByName['eth1'] || (usbNet ? usbNet.getL3Device() : null);
		const usbAddrs = usbNet ? (usbNet.getIPAddrs() || []) : (usbDev && usbDev.getIPAddrs ? usbDev.getIPAddrs() : []);
		const usbUp = !!(usbDev && usbDev.isUp() && (usbDev.getCarrier() !== false) && usbAddrs && usbAddrs.length > 0);

		// 4. LTE / 5G Cellular Modem
		const modemNet = netByName['modem'] || netByName['cellular'] || netByName['lte'];
		const modemDev = devByName['wwan0'] || devByName['cdc-wdm0'] || (modemNet ? modemNet.getL3Device() : null);
		const modemAddrs = modemNet ? (modemNet.getIPAddrs() || []) : [];
		const modemUp = !!(modemDev && modemDev.isUp() && modemAddrs.length > 0);

		// 5. Wired LAN Switch Ports
		const lanNet = netByName['lan'];
		const lanAddrs = lanNet ? (lanNet.getIPAddrs() || []) : [];
		let lanPortsPlugged = 0;
		['lan1', 'lan2'].forEach(lp => {
			if (devByName[lp] && devByName[lp].getCarrier()) lanPortsPlugged++;
		});

		const cards = [
			renderConnectionCard({
				title: 'Ethernet (WAN Port)',
				rawId: wanDev ? wanDev.getName() : 'wan',
				description: 'Wired cable to home modem / Spectrum router',
				connected: wanConnected,
				statusText: wanConnected
					? ('Connected · ' + wanSpeedText)
					: (wanCarrier ? 'Cable Plugged In — Waiting for DHCP' : 'Cable Unplugged — Ready for Spectrum Router'),
				addrs: wanAddrs,
				gateway: wanNet ? wanNet.getGatewayAddr() : null,
				dns: wanNet ? wanNet.getDNSAddrs() : null,
				uptime: wanNet ? wanNet.getUptime() : 0,
				extraNote: 'Automatic Priority #1 (Metric ' + wanMetric + ' · Gigabit Flow Offloading Armed)'
			}),
			renderConnectionCard({
				title: 'Wi-Fi Repeater',
				rawId: staIfname,
				description: 'Wireless internet from another Wi-Fi network',
				connected: repConnected,
				statusText: repConnected
					? ('Connected to ' + (staSsid || 'Upstream Wi-Fi'))
					: 'Not Connected to Upstream Wi-Fi',
				addrs: wwanAddrs,
				gateway: wwanNet ? wwanNet.getGatewayAddr() : null,
				dns: wwanNet ? wwanNet.getDNSAddrs() : null,
				signalText: repConnected ? staSig : null,
				uptime: wwanNet ? wwanNet.getUptime() : 0,
				extraNote: 'Automatic Failover Priority #2 (Metric ' + (uci.get('network', 'wwan', 'metric') || '20') + ')'
			}),
			renderConnectionCard({
				title: 'USB Phone Tethering',
				rawId: usbDev ? usbDev.getName() : 'usb0',
				description: 'Internet shared from a phone over USB cable',
				connected: usbUp,
				statusText: usbUp ? 'Connected' : 'No Phone Plugged In',
				addrs: usbAddrs,
				gateway: usbNet ? usbNet.getGatewayAddr() : null,
				dns: usbNet ? usbNet.getDNSAddrs() : null,
				uptime: usbNet ? usbNet.getUptime() : 0
			}),
			renderConnectionCard({
				title: 'LTE / 5G Cellular Modem',
				rawId: modemDev ? modemDev.getName() : 'wwan0',
				description: 'USB cellular modem or SIM data stick',
				connected: modemUp,
				statusText: modemUp ? 'Connected' : 'No Cellular Modem Plugged In',
				addrs: modemAddrs,
				gateway: modemNet ? modemNet.getGatewayAddr() : null,
				dns: modemNet ? modemNet.getDNSAddrs() : null,
				uptime: modemNet ? modemNet.getUptime() : 0
			}),
			renderConnectionCard({
				title: 'Wired LAN Switch Ports',
				rawId: 'br-lan · lan1, lan2',
				description: 'Devices plugged into DEV-ROUTER Ethernet ports',
				connected: true,
				statusText: lanPortsPlugged > 0
					? ('Connected · ' + lanPortsPlugged + ' Ethernet Port(s) Active')
					: 'Ready · Waiting for Ethernet Devices',
				addrs: lanAddrs,
				uptime: lanNet ? lanNet.getUptime() : 0
			})
		];

		const grid = E('div', {
			'class': 'network-status-table',
			'style': 'display:flex;flex-wrap:wrap;gap:.75em;margin-bottom:1em'
		}, cards);

		const ctstatus = E('table', { 'class': 'table' }, [
			E('tr', { 'class': 'tr' }, [
				E('td', { 'class': 'td left', 'width': '33%' }, [_('Active Network Sessions')]),
				E('td', { 'class': 'td left' }, [ct_max ? progressbar(ct_count, ct_max) : '?'])
			])
		]);

		return E([grid, ctstatus]);
	}
});
