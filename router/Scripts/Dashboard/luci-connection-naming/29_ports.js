'use strict';
'require baseclass';
'require fs';
'require ui';
'require uci';
'require rpc';
'require network';
'require firewall';

const callGetBuiltinEthernetPorts = rpc.declare({
	object: 'luci',
	method: 'getBuiltinEthernetPorts',
	expect: { result: [] }
});

const callNetworkDeviceStatus = rpc.declare({
	object: 'network.device',
	method: 'status',
	params: ['name'],
	expect: { '': {} }
});

function isString(v) {
	return typeof(v) === 'string' && v !== '';
}

function friendlyPortMeta(devName, role) {
	const raw = String(devName || '');
	if (role === 'wan' || raw === 'wan' || raw === 'eth0') {
		return {
			title: 'Ethernet (WAN Port)',
			subtitle: 'Wired cable to home modem / Spectrum router',
			idleText: 'Cable Unplugged — Ready for Spectrum Router',
			rawTag: '(' + raw + ')'
		};
	}
	const m = raw.match(/^lan(\d+)$/i);
	const portNum = m ? (' · Port ' + m[1]) : '';
	return {
		title: 'Wired LAN Switch Ports' + portNum,
		subtitle: 'Devices plugged into DEV-ROUTER Ethernet ports',
		idleText: 'No Cable Plugged In',
		rawTag: '(' + raw + ')'
	};
}

function formatFriendlySpeed(carrier, speed, duplex, meta) {
	if (!carrier) {
		return E('span', { 'style': 'color:#b45309;font-weight:600' }, [meta.idleText]);
	}
	let rateLabel = 'Connected';
	if (speed >= 1000) {
		rateLabel = (speed === 1000) ? 'Connected · 1 Gbps' : ('Connected · ' + (speed / 1000).toFixed(1) + ' Gbps');
	} else if (speed > 0) {
		rateLabel = 'Connected · ' + speed + ' Mbps';
	}
	if (duplex === 'half') {
		rateLabel += ' (Half Duplex)';
	}
	return E('span', {
		'style': 'color:#15803d;font-weight:700',
		'title': speed > 0 ? ('Speed: ' + speed + ' Mbit/s, Duplex: ' + (duplex || 'full')) : 'Link active'
	}, [rateLabel]);
}

function formatStats(portdev) {
	const stats = portdev._devstate('stats') || {};
	const items = [
		_('Received bytes'), '%1024mB'.format(stats.rx_bytes),
		_('Received packets'), '%1000mPkts.'.format(stats.rx_packets),
		_('Transmitted bytes'), '%1024mB'.format(stats.tx_bytes),
		_('Transmitted packets'), '%1000mPkts.'.format(stats.tx_packets),
		_('Receive errors'), '%1000mPkts.'.format(stats.rx_errors),
		_('Transmit errors'), '%1000mPkts.'.format(stats.tx_errors)
	];
	return ui.itemlist(E('span'), items);
}

return baseclass.extend({
	title: _('Physical Ethernet Ports (WAN & Wired LAN Switch Ports)'),

	load() {
		return Promise.all([
			L.resolveDefault(callGetBuiltinEthernetPorts(), []),
			L.resolveDefault(fs.read('/etc/board.json'), '{}'),
			firewall.getZones(),
			network.getNetworks(),
			uci.load('network')
		]);
	},

	render(data) {
		if (L.hasSystemFeature('swconfig'))
			return null;

		const board = JSON.parse(data[1] || '{}');
		let known_ports = [];

		if (Array.isArray(data[0]) && data[0].length > 0) {
			known_ports = data[0].map(port => ({
				...port,
				netdev: network.instantiateDevice(port.device)
			}));
		} else if (L.isObject(board) && L.isObject(board.network)) {
			['wan', 'lan'].forEach(k => {
				if (!L.isObject(board.network[k])) return;
				if (Array.isArray(board.network[k].ports)) {
					board.network[k].ports.forEach(p => {
						known_ports.push({ role: k, device: p, netdev: network.instantiateDevice(p) });
					});
				} else if (isString(board.network[k].device)) {
					const p = board.network[k].device;
					known_ports.push({ role: k, device: p, netdev: network.instantiateDevice(p) });
				}
			});
		}

		known_ports.sort((a, b) => {
			const aw = (a.role === 'wan' || a.device === 'wan') ? 0 : 1;
			const bw = (b.role === 'wan' || b.device === 'wan') ? 0 : 1;
			if (aw !== bw) return aw - bw;
			return L.naturalCompare(a.device, b.device);
		});

		return E('div', {
			'style': 'display:grid;grid-template-columns:repeat(auto-fit, minmax(220px, 1fr));gap:.65em;margin-bottom:1em'
		}, known_ports.map(port => {
			const rawName = port.netdev.getName();
			const meta = friendlyPortMeta(rawName, port.role);
			const speed = port.netdev.getSpeed();
			const duplex = port.netdev.getDuplex();
			const carrier = port.netdev.getCarrier();
			const portIcon = carrier ? 'up' : 'down';

			return E('div', { 'class': 'ifacebox', 'style': 'margin:0;text-align:left' }, [
				E('div', {
					'class': 'ifacebox-head ' + (carrier ? 'active' : ''),
					'style': 'padding:.55em .75em;font-weight:700;display:flex;justify-content:space-between;align-items:center;gap:.4em'
				}, [
					E('span', {}, [meta.title]),
					E('small', { 'style': 'font-weight:400;opacity:.68', 'title': 'Linux interface ' + rawName }, [meta.rawTag])
				]),
				E('div', { 'class': 'ifacebox-body', 'style': 'padding:.65em .75em' }, [
					E('div', { 'style': 'font-size:86%;opacity:.78;margin-bottom:.45em' }, [meta.subtitle]),
					E('div', { 'style': 'display:flex;align-items:center;gap:.55em;margin-bottom:.45em' }, [
						E('img', { 'src': L.resource('icons/port_%s.svg').format(portIcon), 'style': 'width:24px;height:24px' }),
						formatFriendlySpeed(carrier, speed, duplex, meta)
					]),
					E('div', { 'class': 'cbi-tooltip-container', 'style': 'font-size:82%;opacity:.85' }, [
						'\u25b2\u202f%1024.1mB  \u00b7  \u25bc\u202f%1024.1mB'.format(port.netdev.getTXBytes(), port.netdev.getRXBytes()),
						E('span', { 'class': 'cbi-tooltip' }, formatStats(port.netdev))
					])
				])
			]);
		}));
	}
});
