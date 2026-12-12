#!/bin/sh
set -e
hostname_val=$(uci -q get system.@system[0].hostname || echo "DEV-ROUTER")
wan_carrier=$(cat /sys/class/net/wan/carrier 2>/dev/null || echo 0)
wan_speed_raw=$(cat /sys/class/net/wan/speed 2>/dev/null || echo 0)
if [ "$wan_carrier" = "1" ]; then
  if [ "$wan_speed_raw" -ge 1000 ] 2>/dev/null; then
    wan_status="Connected · 1 Gbps"
  elif [ "$wan_speed_raw" -gt 0 ] 2>/dev/null; then
    wan_status="Connected · ${wan_speed_raw} Mbps"
  else
    wan_status="Connected"
  fi
else
  wan_status="Cable Unplugged — Ready for Spectrum Router"
fi

rep_ssid=$(iwinfo phy1-sta0 info 2>/dev/null | sed -n 's/.*ESSID: "\([^"]*\)".*/\1/p' | head -n 1)
[ -n "$rep_ssid" ] || rep_ssid=$(iwinfo phy0-sta0 info 2>/dev/null | sed -n 's/.*ESSID: "\([^"]*\)".*/\1/p' | head -n 1)
if ip -4 route show default 2>/dev/null | grep -Eq 'phy[01]-sta0'; then
  rep_status="Connected to ${rep_ssid:-Upstream Wi-Fi}"
else
  rep_status="Not Connected to Upstream Wi-Fi"
fi

if ip -4 route show default 2>/dev/null | grep -Eq 'usb0|rndis0|ipheth0|eth1'; then
  usb_status="Connected"
else
  usb_status="No Phone Plugged In"
fi

if ip -4 route show default 2>/dev/null | grep -Eq 'wwan0'; then
  modem_status="Connected"
else
  modem_status="No Cellular Modem Plugged In"
fi

lan_ports=0
for lp in lan1 lan2; do
  if [ "$(cat "/sys/class/net/$lp/carrier" 2>/dev/null || echo 0)" = "1" ]; then
    lan_ports=$((lan_ports + 1))
  fi
done

json_escape() {
  printf '%s' "$1" | sed 's/\\/\\\\/g; s/"/\\"/g'
}

printf '{"hostname":"%s","board":' "$(json_escape "$hostname_val")"
ubus call system board
printf ',"system":'
ubus call system info
printf ',"wan":'
wan=$(ubus call network.interface.wan status 2>/dev/null || echo '{}')
printf '%s' "$wan"
printf ',"wwan":'
wwan=$(ubus call network.interface.wwan status 2>/dev/null || echo '{}')
printf '%s' "$wwan"
printf ',"device":'
dev=$(printf '%s' "$wan" | jsonfilter -e '@.l3_device' 2>/dev/null || true)
[ -n "$dev" ] || dev=$(printf '%s' "$wwan" | jsonfilter -e '@.l3_device' 2>/dev/null || true)
case "$dev" in
  ''|*[!a-zA-Z0-9_.:-]*) printf '{}' ;;
  *) ubus call network.device status "{\"name\":\"$dev\"}" 2>/dev/null || printf '{}' ;;
esac
printf ',"uplinks":['
comma=''
for iface in $(awk '$2=="00000000" {print $1}' /proc/net/route | sort -u); do
  case "$iface" in ''|*[!a-zA-Z0-9_.:-]*) continue;; esac
  rx=$(cat "/sys/class/net/$iface/statistics/rx_bytes") || continue
  tx=$(cat "/sys/class/net/$iface/statistics/tx_bytes") || continue
  case "$iface" in
    wan|eth0) label="Ethernet (WAN Port)" ;;
    phy*-sta*) label="Wi-Fi Repeater (${rep_ssid:-Upstream Wi-Fi})" ;;
    usb0|rndis0|ipheth0|eth1) label="USB Phone Tethering" ;;
    wwan0) label="LTE / 5G Cellular Modem" ;;
    *) label="$iface" ;;
  esac
  printf '%s{"name":"%s","label":"%s","rx":%s,"tx":%s}' "$comma" "$iface" "$(json_escape "$label")" "$rx" "$tx"
  comma=,
done
printf '],"connections":['
printf '{"id":"ethernet_wan","title":"Ethernet (WAN Port)","description":"Wired cable to home modem / Spectrum router","status":"%s","raw_device":"wan"},' "$(json_escape "$wan_status")"
printf '{"id":"wifi_repeater","title":"Wi-Fi Repeater","description":"Wireless internet from another Wi-Fi network","status":"%s","raw_device":"phy1-sta0"},' "$(json_escape "$rep_status")"
printf '{"id":"usb_tethering","title":"USB Phone Tethering","description":"Internet shared from a phone over USB cable","status":"%s","raw_device":"usb0"},' "$(json_escape "$usb_status")"
printf '{"id":"cellular_modem","title":"LTE / 5G Cellular Modem","description":"USB cellular modem or SIM data stick","status":"%s","raw_device":"wwan0"},' "$(json_escape "$modem_status")"
printf '{"id":"wifi_5g","title":"DEV-ROUTER-5ghz (Fast Wi-Fi 6)","description":"Local Wi-Fi network broadcasting from DEV-ROUTER","status":"Broadcasting Live","raw_device":"phy0-ap0"},'
printf '{"id":"wifi_2g","title":"DEV-ROUTER-2.4ghz (Long-Range Wi-Fi)","description":"Local Wi-Fi network broadcasting from DEV-ROUTER","status":"Broadcasting Live","raw_device":"phy1-ap0"},'
printf '{"id":"wired_lan","title":"Wired LAN Switch Ports","description":"Devices plugged into DEV-ROUTER Ethernet ports","status":"Connected · %s Port(s) Active","raw_device":"br-lan"}' "$lan_ports"
printf ']}\n'
