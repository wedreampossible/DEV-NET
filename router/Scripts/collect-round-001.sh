#!/bin/sh
(
set -eu
[ "$(hostname)" = wilko-pc ] || { echo 'Expected wilko-pc' >&2; exit 1; }
printf '%s\n' 'LOCAL wilko-pc'
date -Is
set +e
ip -4 -brief address show dev wlo1
ip -4 -brief address show dev enx6c1ff7704846
ip -4 route show default
ip -4 route get 192.168.1.1
nmcli -t -f NAME,DEVICE connection show --active | grep -F ':enx6c1ff7704846' || true
set -e
ssh -F /dev/null -o PreferredAuthentications=publickey -o UpdateHostKeys=no -T -o BatchMode=yes -o ConnectTimeout=5 -o IdentitiesOnly=yes \
  -o StrictHostKeyChecking=yes -o ClearAllForwardings=yes -o ForwardAgent=no \
  -i "$HOME/.ssh/wilko-openwrt" root@192.168.1.1 'sh -s' <<'ROUTER'
board=$(ubus call system board) || exit 1
board_name=$(printf '%s' "$board" | jsonfilter -e '@.board_name') || exit 1
[ "$board_name" = 'glinet,gl-axt1800' ] || { echo 'Board ID differs from expected GL-AXT1800. Stop and review.' >&2; exit 1; }
printf '%s\n' 'REMOTE GL-AXT1800' "$board"
date -Iseconds
uptime
uname -srm
grep -E '^(processor|model name|CPU architecture|Hardware)[[:space:]]*:' /proc/cpuinfo | head -24
grep -E '^(MemTotal|MemAvailable|MemFree|Cached|SwapTotal|SwapFree|Dirty|Writeback):' /proc/meminfo
cat /proc/swaps /proc/partitions
df -h / /rom /overlay /tmp
# Show mount targets and filesystem types. Omit sources and mount options.
awk '{print $2, $3}' /proc/mounts
for f in /sys/class/block/mmcblk0/size /sys/class/block/mmcblk0p*/size; do
  [ -r "$f" ] && printf '%s %s sectors\n' "$f" "$(cat "$f")"
done
for tool in apk block blkid lsblk tune2fs e2fsck swapon zramctl mkfs.ext4 mount df ip nslookup; do
  command -v "$tool" || printf 'Unavailable on PATH: %s\n' "$tool"
done
for p in /dev/mmcblk0p1 /dev/mmcblk0p2 /dev/mmcblk0p3; do
  [ -b "$p" ] || { echo "Missing $p"; continue; }
  if command -v block >/dev/null; then block info "$p"
  elif command -v blkid >/dev/null; then blkid "$p"
  else
    # Read only the first page, which holds the ext superblock or 4 KiB swap header.
    printf 'Header %s ' "$p"
    dd if="$p" bs=4096 count=1 2>/dev/null | hexdump -v -e '1/1 "%02x\n"' | awk '
      {for (i=1; i<=NF; i++) b[n++]=$i}
      END {
        if (n!=4096) {print "unavailable"; exit}
        magic=""; for (i=4086;i<4096;i++) magic=magic b[i]
        if (b[1080] b[1081]=="53ef") {type="ext-family"; start=1128}
        else if (magic=="53574150535041434532") {type="swap-v1"; start=1036}
        else {print "unrecognized"; exit}
        printf "%s UUID=",type
        for (i=0;i<16;i++) {
          if (i==4 || i==6 || i==8 || i==10) printf "-"
          printf "%s",b[start+i]
        }
        print ""
      }'
  fi
done
if command -v apk >/dev/null; then
  apk list --installed
  if apk info -e block-mount >/dev/null; then echo 'block-mount installed'; else echo 'block-mount check negative or failed'; fi
fi
if [ -f /etc/config/fstab ]; then
  # Return only mount policy fields and simple values. Omit free-form mount options.
  uci -q show fstab | awk -F= '
    $1 ~ /^fstab\.[^.]+$/ && $2 ~ /^(global|mount|swap)$/ {print}
    $1 ~ /\.(uuid|enabled|enabled_fsck|target|device|anon_swap|auto_swap|anon_mount|auto_mount|delay_root|check_fs)$/ && $2 ~ /^\047[[:alnum:]_.\/-]+\047$/ {print}'
else echo 'No /etc/config/fstab'; fi
printf '\nStorage boot indicators\n'
for d in /rom/etc/modules-boot.d /etc/modules-boot.d /rom/lib/preinit /lib/preinit; do
  [ -d "$d" ] && ls "$d"
done
for f in /rom/sbin/block /sbin/block; do [ ! -e "$f" ] || ls -l "$f"; done
grep -Ei '(^|_)(mmc|sdhci|ext4|jbd2|mbcache)' /proc/modules
if [ -r /proc/config.gz ]; then
  zcat /proc/config.gz | grep -E '^CONFIG_(MMC|MMC_BLOCK|MMC_SDHCI|MMC_SDHCI_MSM|EXT4_FS)='
fi
dmesg | grep -Ei 'mmc[0-9]|sdhci|EXT4-fs|extroot|mount_root' | grep -Eiv 'command line|cmdline|password|secret|token|key=' | tail -80
printf '\nEnabled startup links\n'
ls /etc/rc.d/S* 2>/dev/null
printf '\nRunning procd instances (names only)\n'
ubus call service list | awk '/^	"[^"]+": [{]/ { print $1 }'
# Compare process CPU ticks across a two-second interval and rank resident memory.
# Fields after the closing parenthesis of /proc/PID/stat start at kernel field 3.
sample() {
  for f in /proc/[0-9]*/stat; do
    [ -r "$f" ] || continue
    awk -v phase="$1" '{pid=$1; name=$0; sub(/^[0-9]+ \(/,"",name); sub(/\) .*/,"",name); gsub(/[^A-Za-z0-9_.:-]/,"_",name);
      sub(/^.*\) /,""); print phase,pid,name,$12+$13,$22,$20}' "$f" 2>/dev/null
  done
}
rows=$({ sample A; sleep 2; sample B; } | awk '
  $1=="A" {a[$2]=$4; start[$2]=$6; next}
  $1=="B" && ($2 in a) && start[$2]==$6 {print $4-a[$2],$5,$2,$3}')
echo 'Columns: CPU ticks elapsed, RSS pages, PID, process name. Top CPU then top RSS.'
printf '%s\n' "$rows" | sort -nr | head -12
printf '%s\n' "$rows" | awk '{print $2,$1,$3,$4}' | sort -nr | awk '{print $2,$1,$3,$4}' | head -12
ip -o link show | awk -F': ' '{print $2}'
ip -4 -o addr show | awk '{print $2,$4}'
ip -4 route show
ip -4 rule show
ip -4 route get 1.1.1.1
ping -c 2 -W 2 1.1.1.1 && echo 'IPv4 echo passed' || echo 'IPv4 echo unanswered or probe failed'
nslookup openwrt.org >/dev/null 2>&1 && echo 'DNS lookup passed' || echo 'DNS lookup failed'
ROUTER
)
