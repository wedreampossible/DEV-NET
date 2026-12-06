# Shared by the preview and the OpenWrt service.
export LC_ALL=C
home_percent=${HOME_PERCENT:-50}
interval=${PROBE_INTERVAL:-5}
targets=${PROBE_TARGETS:-"1.1.1.1 9.9.9.9"}
case "$home_percent" in ''|*[!0-9]*) exit 2 ;; esac
case "$interval" in ''|*[!0-9]*) exit 2 ;; esac
[ "$home_percent" -ge 1 ] && [ "$home_percent" -le 99 ] && [ "$interval" -ge 1 ] || exit 2

# A missing lease clears eligibility at the next sample. A changed gateway must
# qualify again. Two successful samples promote a link; three misses demote it.
sample() {
    local dev="$1" old good bad active gateway target responding
    IFS=, read -r old good bad active <<STATE
$2
STATE
    gateway=$(ip -4 route show table main default dev "$dev" 2>/dev/null |
        awk '$1=="default" && $2=="via" && $0 !~ /linkdown/ {print $3; exit}')
    if [ -z "$gateway" ]; then echo '-,0,0,-'; return; fi
    if [ "$gateway" != "$old" ]; then good=0; bad=0; active=-; fi
    responding=no
    for target in $targets; do
        if ping -4 -n -c 1 -W 1 -I "$dev" "$target" >/dev/null 2>&1; then
            responding=yes
            break
        fi
    done
    if [ "$responding" = yes ]; then
        bad=0
        if [ "$good" -lt 2 ]; then good=$((good+1)); fi
        if [ "$good" -ge 2 ]; then active=$gateway; fi
    else
        good=0
        if [ "$bad" -lt 3 ]; then bad=$((bad+1)); fi
        if [ "$bad" -ge 3 ]; then active=-; fi
    fi
    printf '%s,%s,%s,%s\n' "$gateway" "$good" "$bad" "$active"
}

route_plan() {
    local table="$1" gateway="$2" dev="$3"
    # The higher metric guard survives removal of the device-bound route.
    echo "IP route replace unreachable default metric 32760 proto 196 table $table"
    if [ "$gateway" = - ]; then
        echo "IP route replace unreachable default metric 10 proto 196 table $table"
    else
        echo "IP route replace default via $gateway dev $dev onlink metric 10 proto 196 table $table"
    fi
}

emit_plan() {
    local home="$1" cell="$2" mode rule newflow slots tag
    case "$home,$cell" in
        -,-) mode=offline ;; -,*) mode=cellular ;; *,-) mode=home ;; *) mode=balanced ;;
    esac
    echo "BEGIN $mode $home $cell"
    # These rules are installed once, after verifying exclusive ownership.
    echo 'RULE rule add pref 20149 iif br-lan lookup main suppress_prefixlength 0'
    echo 'RULE rule add pref 20150 iif br-lan fwmark 0x10000000/0x30000000 lookup 20150'
    echo 'RULE rule add pref 20160 iif br-lan fwmark 0x20000000/0x30000000 lookup 20160'
    route_plan 20150 "$home" phy0-sta0
    route_plan 20160 "$cell" usb0
    # Router-originated traffic uses its ordinary routes except when only USB is
    # healthy. Give marked Tailscale underlay sockets the same fallback, ahead
    # of Tailscale's own main-table shortcut. Keep on-link routes ahead of it.
    echo 'RULE rule add pref 5208 iif lo fwmark 0x80000/0xff0000 lookup main suppress_prefixlength 0'
    echo 'RULE rule add pref 5209 iif lo fwmark 0x80000/0xff0000 lookup 20161'
    echo 'RULE rule add pref 20147 iif lo lookup main suppress_prefixlength 0'
    echo 'RULE rule add pref 20148 iif lo lookup 20161'
    if [ "$mode" = cellular ]; then
        echo "IP route replace default via $cell dev usb0 onlink metric 10 proto 196 table 20161"
    else
        echo 'IP route replace throw default metric 10 proto 196 table 20161'
    fi
    echo 'NFT add table ip smartwan05 { comment "wilko-balance"; }' 
    echo 'NFT add chain ip smartwan05 select_wan { type filter hook prerouting priority mangle; policy accept; }'
    echo 'NFT flush chain ip smartwan05 select_wan'
    rule='NFT add rule ip smartwan05 select_wan'
    echo "$rule iifname != \"br-lan\" return"
    echo "$rule ct direction reply return"
    echo "$rule fib daddr type != unicast return"
    echo "$rule ip daddr { 0.0.0.0/8, 10.0.0.0/8, $(printf '%s.0.0/10' 100.64), 127.0.0.0/8, 169.254.0.0/16, 172.16.0.0/12, $(printf '%s.0.0/16' 192.168), 224.0.0.0/4, 240.0.0.0/4 } return"
    newflow='ct state new ct mark & 0x30000000 == 0'
    case "$mode" in
        balanced)
            # Evenly space the home slots over a 100-connection cycle.
            slots=$(awk -v w="$home_percent" 'BEGIN {
                for (i=0;i<100;i++) if ((i*w)%100 < w) {printf "%s%d",sep,i; sep=", "}
            }')
            echo "$rule $newflow numgen inc mod 100 { $slots } ct mark set ct mark | 0x10000000"
            echo "$rule $newflow ct mark set ct mark | 0x20000000" ;;
        home) echo "$rule $newflow ct mark set ct mark | 0x10000000" ;;
        cellular) echo "$rule $newflow ct mark set ct mark | 0x20000000" ;;
        offline) echo "$rule $newflow drop" ;;
    esac
    # Linux 6.12 supports bitwise operations with an immediate operand here.
    for tag in 0x10000000 0x20000000; do
        echo "$rule ct mark & 0x30000000 == $tag meta mark set (meta mark & 0xcfffffff) | $tag"
    done
    echo END
}
