'use strict';
'require baseclass';
'require dom';
'require network';
'require uci';
'require fs';
'require rpc';
'require firewall';

function friendlyRadioTitle(radio, networks) {
	const rname = radio.getName();
	const band = uci.get('wireless', rname, 'band') || (rname === 'radio0' ? '5g' : '2g');
	const hasSta = (networks || []).some(n => (uci.get('wireless', n.sid, 'mode') || '') === 'sta');
	if (band === '5g') {
		return {
			title: 'DEV-ROUTER-5ghz (Fast Wi-Fi 6)',
			subtitle: 'Local 5 GHz 80 MHz Wi-Fi 6 network broadcasting from DEV-ROUTER',
			rawTag: '(' + rname + ')'
		};
	}
	return {
		title: hasSta ? 'DEV-ROUTER-2.4ghz (Long-Range Wi-Fi) + Wi-Fi Repeater' : 'DEV-ROUTER-2.4ghz (Long-Range Wi-Fi)',
		subtitle: hasSta
			? 'Local 2.4 GHz Wi-Fi broadcast + wireless internet repeater link'
			: 'Local 2.4 GHz long-range Wi-Fi network broadcasting from DEV-ROUTER',
		rawTag: '(' + rname + ')'
	};
}

function friendlyWifiBadgeLabel(net) {
	const mode = uci.get('wireless', net.sid, 'mode') || '';
	const ssid = net.getActiveSSID() || uci.get('wireless', net.sid, 'ssid') || '?';
	if (mode === 'sta' || String(net.getActiveMode()).toLowerCase().includes('client')) {
		return {
			roleLabel: 'Wi-Fi Repeater',
			statusLabel: 'Connected to ' + ssid,
			desc: 'Wireless internet from another Wi-Fi network'
		};
	}
	if (ssid.toLowerCase().includes('5ghz')) {
		return {
			roleLabel: 'DEV-ROUTER-5ghz (Fast Wi-Fi 6)',
			statusLabel: 'Broadcasting Live',
			desc: 'Local Wi-Fi network broadcasting from DEV-ROUTER'
		};
	}
	if (ssid.toLowerCase().includes('2.4ghz')) {
		return {
			roleLabel: 'DEV-ROUTER-2.4ghz (Long-Range Wi-Fi)',
			statusLabel: 'Broadcasting Live',
			desc: 'Local Wi-Fi network broadcasting from DEV-ROUTER'
		};
	}
	return {
		roleLabel: ssid,
		statusLabel: 'Broadcasting Live',
		desc: 'Local Wi-Fi network broadcasting from DEV-ROUTER'
	};
}

return baseclass.extend({
	title: _('Local Wi-Fi Networks & Wi-Fi Repeater'),

	WPSTranslateTbl: {
		Disabled: _('Disabled'),
		Active: _('Active'),
		'Timed-out': _('Timed-out'),
		Overlap: _('Overlap'),
		Unknown: _('Unknown')
	},

	callSessionAccess: rpc.declare({
		object: 'session',
		method: 'access',
		params: ['scope', 'object', 'function'],
		expect: { 'access': false }
	}),

	wifirate(rate) {
		let s = `${rate.rate / 1000}\xa0${_('Mbit/s')}, ${rate.mhz}\xa0${_('MHz')}`;
		if (rate?.ht || rate?.vht)
			s += [
				rate?.vht && `, VHT-MCS\xa0${rate?.mcs}`,
				rate?.nss && `, VHT-NSS\xa0${rate?.nss}`,
				rate?.ht && `, MCS\xa0${rate?.mcs}`,
				rate?.short_gi && ', ' + _('Short GI').replace(/ /g, '\xa0')
			].filter(Boolean).join('');
		if (rate?.he)
			s += [
				`, HE-MCS\xa0${rate?.mcs}`,
				rate?.nss && `, HE-NSS\xa0${rate?.nss}`,
				rate?.he_gi && `, HE-GI\xa0${rate?.he_gi}`,
				rate?.he_dcm && `, HE-DCM\xa0${rate?.he_dcm}`
			].filter(Boolean).join('');
		return s;
	},

	handleDelClient(wifinet, mac, ev, cmd) {
		const exec = cmd || 'disconnect';
		dom.parent(ev.currentTarget, '.tr').style.opacity = 0.5;
		ev.currentTarget.classList.add('spinning');
		ev.currentTarget.disabled = true;
		ev.currentTarget.blur();
		wifinet.disconnectClient(mac, true, 5, 60000);
		if (exec == 'addlist') {
			wifinet.maclist.push(mac);
			uci.set('wireless', wifinet.sid, 'maclist', wifinet.maclist);
			return uci.save().then(L.bind(L.ui.changes.init, L.ui.changes)).then(L.bind(L.ui.changes.displayChanges, L.ui.changes));
		}
	},

	renderbox(radio, networks) {
		let chan = null, freq = null, rate = null, coco = null, noise = null, tx_power = null;
		const badges = [];
		const meta = friendlyRadioTitle(radio, networks);

		for (let i = 0; i < networks.length; i++) {
			const net = networks[i];
			const is_assoc = (net.getBSSID() != Array(6).fill('00').join(':') && net.getChannel() && !net.isDisabled());
			const quality = net.getSignalPercent();
			let icon;
			if (net.isDisabled()) icon = L.resource('icons/signal-none.svg');
			else if (quality <= 0) icon = L.resource('icons/signal-000-000.svg');
			else if (quality < 25) icon = L.resource('icons/signal-000-025.svg');
			else if (quality < 50) icon = L.resource('icons/signal-025-050.svg');
			else if (quality < 75) icon = L.resource('icons/signal-050-075.svg');
			else icon = L.resource('icons/signal-075-100.svg');

			const fl = friendlyWifiBadgeLabel(net);
			const ifname = net.getIfname() || net.getName();
			const badge = renderBadge(
				icon,
				'%s: %d dBm / %s: %d%% (%s)'.format(_('Signal'), net.getSignal(), _('Quality'), quality, ifname),
				_('Connection'), fl.roleLabel + ' (' + ifname + ')',
				_('Role'), fl.desc,
				_('Status'), is_assoc ? fl.statusLabel : (net.isDisabled() ? _('Disabled') : _('Not Connected')),
				_('Wi-Fi Name (SSID)'), net.getActiveSSID() || '?',
				_('Security'), is_assoc ? net.getActiveEncryption() : null,
				_('Connected Clients'), (uci.get('wireless', net.sid, 'mode') === 'ap' && is_assoc) ? String(net.assoclist.length || 0) : null
			);
			badges.push(badge);

			chan = (chan != null) ? chan : net.getChannel();
			coco = (coco != null) ? coco : net.getCountryCode();
			freq = (freq != null) ? freq : net.getFrequency();
			rate = (rate != null) ? rate : net.getBitRate();
			noise = (noise != null) ? noise : net.getNoise();
			tx_power = (tx_power != null) ? tx_power : net.getTXPower();
		}

		return E('div', { 'class': 'ifacebox', 'style': 'min-width:300px;flex:1 1 340px' }, [
			E('div', {
				'class': 'ifacebox-head ' + (radio.isUp() ? 'active' : ''),
				'style': 'padding:.55em .8em;display:flex;justify-content:space-between;align-items:center;gap:.5em'
			}, [
				E('strong', {}, [meta.title]),
				E('small', { 'style': 'opacity:.68;font-weight:400' }, [meta.rawTag])
			]),
			E('div', { 'class': 'ifacebox-body left', 'style': 'padding:.65em .8em' }, [
				E('div', { 'style': 'font-size:86%;opacity:.8;margin-bottom:.5em' }, [meta.subtitle]),
				L.itemlist(E('span'), [
					_('Channel & Band'), chan ? '%d (%.3f %s)'.format(chan, freq, _('GHz')) : null,
					_('Link Rate'), rate ? '%d %s'.format(rate, _('Mbit/s')) : null,
					_('Transmit Power'), tx_power ? '%.0f %s'.format(tx_power, _('dBm')) : null,
					_('Noise Floor'), noise ? '%.0f %s'.format(noise, _('dBm')) : null,
					_('Region'), coco ? '%s'.format(coco) : null
				]),
				E('div', { 'style': 'margin-top:.5em;display:flex;flex-direction:column;gap:.35em' }, badges)
			])
		]);
	},

	load() {
		return Promise.all([
			network.getWifiDevices(),
			network.getWifiNetworks(),
			network.getHostHints(),
			this.callSessionAccess('access-group', 'luci-mod-status-index-wifi', 'read'),
			this.callSessionAccess('access-group', 'luci-mod-status-index-wifi', 'write'),
			firewall.getZones(),
			L.hasSystemFeature('wifi') ? L.resolveDefault(uci.load('wireless')) : L.resolveDefault()
		]).then(L.bind(data => {
			const tasks = [];
			const nets = data[1];
			for (let i = 0; i < nets.length; i++) {
				tasks.push(L.resolveDefault(nets[i].getAssocList(), []).then(L.bind((net, list) => {
					net.assoclist = list.sort((a, b) => (a.mac > b.mac));
				}, this, nets[i])));
			}
			return Promise.all(tasks).then(() => data);
		}, this));
	},

	render(data) {
		const radios = data[0];
		const networks = data[1];
		const hosthints = data[2];
		const hasReadPermission = data[3];
		const hasWritePermission = data[4];
		const zones = data[5];

		const table = E('div', { 'class': 'network-status-table', 'style': 'display:flex;flex-wrap:wrap;gap:.75em' });
		const sortedRadios = radios.slice().sort((a, b) => (a.getName() > b.getName() ? 1 : -1));
		for (let i = 0; i < sortedRadios.length; i++) {
			table.appendChild(this.renderbox(sortedRadios[i], networks.filter(net => net.getWifiDeviceName() == sortedRadios[i].getName())));
		}
		if (!table.lastElementChild)
			return null;

		const assoclist = E('table', { 'class': 'table assoclist', 'id': 'wifi_assoclist_table' }, [
			E('tr', { 'class': 'tr table-titles' }, [
				E('th', { 'class': 'th nowrap' }, _('Wi-Fi Connection')),
				E('th', { 'class': 'th hide-xs' }, _('MAC address')),
				E('th', { 'class': 'th' }, _('Host')),
				E('th', { 'class': 'th' }, '%s / %s'.format(_('Signal'), _('Noise'))),
				E('th', { 'class': 'th' }, '%s / %s'.format(_('RX Rate'), _('TX Rate')))
			])
		]);

		const rows = [];
		for (let i = 0; i < networks.length; i++) {
			const fl = friendlyWifiBadgeLabel(networks[i]);
			const macfilter = uci.get('wireless', networks[i].sid, 'macfilter');
			const maclist = {};
			if (macfilter != null && macfilter != 'disable') {
				networks[i].maclist = L.toArray(uci.get('wireless', networks[i].sid, 'maclist'));
				for (let j = 0; j < networks[i].maclist.length; j++) {
					maclist[networks[i].maclist[j].toUpperCase()] = true;
				}
			}
			for (let k = 0; k < networks[i].assoclist.length; k++) {
				const bss = networks[i].assoclist[k];
				const name = hosthints.getHostnameByMACAddr(bss.mac);
				const ipv4 = hosthints.getIPAddrByMACAddr(bss.mac);
				const ipv6 = hosthints.getIP6AddrByMACAddr(bss.mac);
				const q = Math.min((bss.signal + 110) / 70 * 100, 100);
				let icon;
				if (q == 0) icon = L.resource('icons/signal-000-000.svg');
				else if (q < 25) icon = L.resource('icons/signal-000-025.svg');
				else if (q < 50) icon = L.resource('icons/signal-025-050.svg');
				else if (q < 75) icon = L.resource('icons/signal-050-075.svg');
				else icon = L.resource('icons/signal-075-100.svg');

				const sig_value = bss.noise ? '%d/%d\xa0%s'.format(bss.signal, bss.noise, _('dBm')) : '%d\xa0%s'.format(bss.signal, _('dBm'));
				const sig_title = bss.noise
					? '%s: %d %s / %s: %d %s / %s %d'.format(_('Signal'), bss.signal, _('dBm'), _('Noise'), bss.noise, _('dBm'), _('SNR'), bss.signal - bss.noise)
					: '%s: %d %s'.format(_('Signal'), bss.signal, _('dBm'));

				let hint;
				if (name && ipv4 && ipv6) hint = '%h <span class="hide-xs">(%s, %s)</span>'.format(name, ipv4, ipv6);
				else if (name && (ipv4 || ipv6)) hint = '%h <span class="hide-xs">(%s)</span>'.format(name, ipv4 || ipv6);
				else hint = name || ipv4 || ipv6 || '?';

				const row = [
					E('span', { 'class': 'ifacebadge', 'title': networks[i].getI18n(), 'data-ifname': networks[i].getIfname(), 'data-ssid': networks[i].getActiveSSID() }, [
						E('img', { 'src': L.resource('icons/wifi.svg'), 'style': 'width:28px;height:28px' }),
						E('span', {}, [' ', fl.roleLabel, E('small', { 'style': 'opacity:.68' }, [' (', networks[i].getIfname(), ')'])])
					]),
					bss.mac,
					hint,
					E('span', { 'class': 'ifacebadge', 'title': sig_title }, [
						E('img', { 'src': icon }),
						E('span', {}, [' ', sig_value])
					]),
					E('span', {}, [E('span', this.wifirate(bss.rx)), E('br'), E('span', this.wifirate(bss.tx))])
				];

				if (networks[i].isClientDisconnectSupported() && hasWritePermission) {
					if (assoclist.firstElementChild.childNodes.length < 6)
						assoclist.firstElementChild.appendChild(E('th', { 'class': 'th cbi-section-actions' }));
					row.push(E('button', {
						'class': 'cbi-button cbi-button-remove',
						'click': L.bind(this.handleDelClient, this, networks[i], bss.mac)
					}, [_('Disconnect')]));
				} else {
					row.push('-');
				}
				rows.push(row);
			}
		}

		cbi_update_table(assoclist, rows, E('em', _('No information available')));
		return E([table, hasReadPermission ? E('h3', _('Associated Stations')) : E([]), hasReadPermission ? assoclist : E([])]);
	}
});
