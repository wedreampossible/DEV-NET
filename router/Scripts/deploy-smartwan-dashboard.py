#!/usr/bin/env python3
"""Install the SmartWAN LuCI application over the project's pinned Ethernet SSH."""
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import argparse
import os
import runpy
import subprocess
import sys

HERE=Path(__file__).resolve().parent
SRC=HERE/'Dashboard'
FILES={
    'check-phone.uc':'/usr/share/wilko-dashboard/check-phone.uc',
    'paused.nft':'/usr/share/wilko-dashboard/paused.nft',
    'lucide-license.txt':'/www/luci-static/resources/wilko-dashboard/lucide-license.txt',
    'panel.css':'/www/luci-static/resources/wilko-dashboard/panel.css',
    'panel.html':'/www/luci-static/resources/wilko-dashboard/panel.html',
    'smartwan.js':'/www/luci-static/resources/view/wilko/smartwan.js',
    'acl.json':'/usr/share/rpcd/acl.d/wilko-smartwan-dashboard.json',
    'wilko.usage':'/usr/libexec/rpcd/wilko.usage',
    'usb-meter-arm64':'/usr/libexec/wilko-usb-usage',
    'usb-meter-init':'/etc/init.d/wilko-usb-usage',
    'wilko.dashboard':'/usr/libexec/rpcd/wilko.dashboard',
    'wilko.speed':'/usr/libexec/rpcd/wilko.speed',
    'speed-arm64':'/usr/libexec/wilko-dashboard-speed',
    'uplinks-arm64':'/usr/libexec/wilko-uplink-policy',
    'wilko.uplinks':'/usr/libexec/rpcd/wilko.uplinks',
    'balance-engine.sh':'/usr/libexec/wilko-smartwan/balance-engine.sh',
    'menu.json':'/usr/share/luci/menu.d/wilko-smartwan-dashboard.json',
    'index.html':'/www/smartwan/index.html',
}
INSTALL=r"""
exec 7>/var/lock/wilko-dashboard-install.lock
flock -x 7
work=$(mktemp -d /tmp/wilko-dashboard.XXXXXX)
done_install=0
meter=/etc/init.d/wilko-usb-usage
started_meter=0
enabled_meter=0
policy=/etc/nftables.d/42-wilko-uplinks.nft
if [ USAGE_ONLY = 1 ]; then
    grep -q '^# smartwan-uplinks auto ' "$policy" || die 'Automatic policy is not active'
    sha256sum "$policy" /etc/config/network /etc/config/firewall /usr/libexec/wilko-uplink-policy > "$work/policy-before"
fi
cleanup() {
    if [ "$done_install" = 0 ]; then
        if [ "$enabled_meter" = 1 ]; then "$meter" disable || :; fi
        if [ "$started_meter" = 1 ]; then "$meter" stop || :; fi
    fi
    if [ "$done_install" = 0 ] && [ -s "$work/added" ]; then
        while read -r key target; do
            if [ -f "$target" ] && cmp -s "$work/$key" "$target"; then
                if [ -e "$work/before/$key" ]; then
                    scratch=$(mktemp "${target%/*}/.dashboard-restore.XXXXXX")
                    cp -p "$work/before/$key" "$scratch" && mv -f "$scratch" "$target"
                else
                    rm -f "$target"
                fi
            fi
        done < "$work/added"
        rm -f /tmp/luci-indexcache.*.json
        /etc/init.d/rpcd reload || :
    fi
    rm -rf "$work"
}
trap cleanup EXIT
cd "$work"
cat > payload.tar
echo 'TAR_HASH  payload.tar' | sha256sum -cs -
tar xf payload.tar
sha256sum -cs SHA256SUMS
cat > targets <<'FILES'
TARGETS
FILES
mkdir before
while read -r key target; do
    if [ -e "$target" ] || [ -L "$target" ]; then
        [ -f "$target" ] && [ ! -L "$target" ] || die "Unexpected target: $target"
        if ! cmp -s "$key" "$target"; then
            # Only replace exact files previously published on this router.
            case "$key" in
                wilko.speed) known="a75930d11fce6983504707c09fd7a3793e111481c7c2ceecc4835c1d0dbee5e8 713e5d4d42a68c45a227df4d1ac9c0a771b2145f3bc4f1182a426ba3f5d4b900 3fe36a231f5b4620ab623fdf5fe9e364a1a5fcdec57383e7ca0076d1092b647c";;
                acl.json) known="b91ec7bb8c7cbc0da0d74fb2be2f97322ad6537708124e2005896aa5ae0d6593 502463ab12d5d730562aaf14511cbad469668fba88fa0a2512ea9e9a1b656968 658a93dc5c7d3822aa8d08c130d267a8f5e766e6b59ec748375cf996e0605714 98403425596e4422d861ec45f39275b01e1c5981a33015af2999415336e70c24 2a6b8d3cd5b6db2d637733c35411a3de0ac35b11526a18b3c9a676bba09ad917";;
                panel.css) known="46947b146e242bd48fb185f5f7e58c72c7417f1e2d3c1620875b39a0f5b7779b 10e423f98517856b86e942a8fea233e09b3a7ebea580a468e46eb125f4e1deef 204d6f44aa388bfdb85a704b12be21248b1eb1651d9aaad8872de68e5d697fef 5f90bcc61d99d347fe2db610f89123a4116eb11589e334155db574431d3aedc8 5717bd132ef220ae53ca668914833f06439959780c22537b51415b0b7cf77a0c 8156de70af2b65b3b9f829356b96f2b5ec162e59d289c7f2522b441e0d434a2c";;
                panel.html) known="5390866f13d98353f103f9fe13f0857a1b12068f9007184b7ff5cb56e864a760 456f8b1673f6b5e27e899a2facbb609cd83857150260c7c23fda36afdb4e95be 8b7d88f18d641dce1866a8725c7bed195ccdbcacda80963368eca53a160ebc58 c2744468ddc090ff0d621745da31ff3ae63b1864d3a5181768952a68cd43de5a 96623d192d95eb14b01369e8b486e1cb0e70c8d6646e7bfde201d9ba3ed7908c d217acc9ff56a2f4cf0586d6a3f2e0101cb563d97b0901cf08f5629a070fa6fe 457b7beea0fa95770a01eed824f7b40b9105a88b94e3fb9132759901c1355603 a6ec4c232ab1e89e823724d784f40e3a022a80c305373c1f52ea2b4b7e63060d";;
                smartwan.js) known="856906b359d448967963a862017c11d171a99737c6058764f903428bd1b5e280 9f28d8dacdbbc9e84a418ecf9be3ca9a6d6e98a28ee1b57abe4786aee79e7e36 231ca4297aa388989744ca475e0f542a04da894b3effca9b516ff01d89427dc2 f905e2b9bbd5ccd2b54501976156727e8647f31161bef4ffdf573b689d1b7c75 c4d0cba2ea2efa1e8a83983c4127d055240d1ac6d02c6f811b172eace5c11519 049d11788df5ab65a028a0b0e4d3708d88fc01935c7231c3b403f3428f606c97 18a35e7515dd413f28d0e1364cc1df511c8ee70057a31851743b11606c0670bf c2ad94dacf4cbab11aca37f56620e91657d55643a0eb9f151fde7d9cec693401 182d4e7a7133e0188d1defe8f5a5846f22b4f9a130535575deb39528702802d5 eeaa54a6f9970abef1a0b45bc4da3d4c7112300112ac1335486d69e66134d76c 2569700f89cf6702be73dd2f7a2888cfd0721c177857ee43e890925718069691 6d2335d832602ba6c965ac35e3560b19c39461a7335455c6623ad1ac3bc7fbe2";;
                uplinks-arm64) known="d16598027741530dc1447d471c8cdf7b6efe9a9e1caa83947e34167e0adaf866 a4e27f07ee8dfd14cc7112acb935bb4be9af06e96b4284a63ae42bfbd05f5746";;
                speed-arm64) known="36fde6b6a71674a5fad163186c81d6f1cb95f0ab0e8d7c246ba3fdab94f80d8b 806152bc658b50ae00f85e4da611876ba05c2d3b65edd03ea6428e8ffe730caa 84022358a0d8b227779f7075c8f5699a2aba40fe07f065c21adeca14b977e05d 96bc68dd47fab02142e38e4dfac0376069f462bd5992f306f559b854d5edea72 807f52ecad049745a7f9841ff678a611d5be79b4239e4073f97192c991ddeac5";;
                wilko.dashboard) known="13c5721e75010ee499b024307fe2f999e1aa6c09eb25e34c4c41d07681ae4173 70c5d90290417788cec97b6f3212e0c61a785c2f5bcbc8b3e5c27d5e03f8b72d";;
                balance-engine.sh) known="0a89f19c79b3e4b2c0314fa4ee32844820654aa637d756de1a947be1a53c7aa9";;
                index.html) known="bb5456be102b31c23515884191031fd461f57c1bc94327b06e16eef3a0fdb01f 09ac2cf86a7948f90550ff28c0b4b077fab89af87228495bf54be4458ba69c7a";;
                check-phone.uc) known="1b8d3e77fec0213184de7e99841c8b1ece028b200166202b9ae26cf56aabc3a4 05f23ead895475ce9d045c3b406f148c240b73112b860c3f4be9180b742969f7 bebc75c0ae63adc001377d39cfff1c28e82b7b4d7208f2b3b310406156f14f68 dbb8c0beeaf7cd244093ea892457738b10f4865924b5f4e71bd270457e76b437";;
                menu.json) known="cc711e68b02a2203e5ee2ec40d99d4ce3f1311f3fa40f9f55690cbb4db976821";;
                *) die "Existing file differs: $target";;
            esac
            actual=$(sha256sum "$target" | cut -d' ' -f1)
            case " $known " in *" $actual "*) :;; *) die "Modified live file: $target";; esac
            cp -p "$target" "before/$key"
        fi
    fi
done < targets
if [ ! -f /usr/libexec/rpcd/wilko.dashboard ]; then
    [ ! -e /etc/nftables.d/39-wilko-dashboard-pause.nft ] || die 'Pause include occupied'
    if nft list chain inet fw4 wilko_cell_pause >/dev/null 2>&1; then die 'Pause chain occupied'; fi
fi
# Run the shell in OpenWrt and the live restricted policy check before publishing.
sh -n wilko.usage
sh -n usb-meter-init
if [ USAGE_ONLY = 0 ]; then
sh -n wilko.dashboard
sh -n wilko.speed
sh -n wilko.uplinks
sh -n balance-engine.sh
ucode -c -o compiled.uc check-phone.uc
if [ ! -f /usr/libexec/rpcd/wilko.dashboard ]; then
tailscale status --json > status.json
tailscale debug prefs > prefs.json
tailscale debug netmap > netmap.json
ucode check-phone.uc status.json prefs.json netmap.json
rm -f prefs.json netmap.json status.json
fi
fi
while read -r key target; do
    if [ -f "$target" ] && cmp -s "$key" "$target"; then continue; fi
    if [ -f "before/$key" ]; then cmp -s "before/$key" "$target" || die "Concurrent dashboard edit"; fi
    dir=${target%/*}; mkdir -p "$dir"
    # New public resource directories need traversal by uhttpd CGI workers.
    case "$dir" in /www/smartwan|/www/luci-static/resources/wilko-dashboard|/www/luci-static/resources/view/wilko) chmod 0755 "$dir";; esac
    scratch=$(mktemp "$dir/.wilko-dashboard.XXXXXX")
    cp "$key" "$scratch"
    case "$key" in wilko.usage|usb-meter-init|usb-meter-arm64|wilko.dashboard|wilko.speed|wilko.uplinks|speed-arm64|uplinks-arm64|balance-engine.sh) chmod 0755 "$scratch";; *) chmod 0644 "$scratch";; esac
    echo "$key $target" >> added
    mv "$scratch" "$target"
done < targets
rm -f /tmp/luci-indexcache.*.json
/etc/init.d/rpcd reload
if ! "$meter" running; then
    started_meter=1
    "$meter" start
fi
ok=0
for i in 1 2 3 4 5 6 7 8 9 10; do
    if ! ubus call wilko.usage status > meter.json ||
        ! jsonfilter -i meter.json -e '@.meter.since' | grep -q '^[1-9][0-9]*$'; then sleep 1; continue; fi
    if [ USAGE_ONLY = 1 ]; then ok=1; break; fi
    if ubus call wilko.dashboard status > initial.json 2>/dev/null &&
        ubus call wilko.speed status > speed.json 2>/dev/null &&
        ubus call wilko.uplinks status > uplinks.json &&
        [ "$(jsonfilter -i uplinks.json -e '@.ok')" = true ] &&
        [ -n "$(jsonfilter -i speed.json -e '@.running')" ]; then ok=1; break; fi
    sleep 1
done
[ "$ok" = 1 ] || die 'Dashboard registration failed'
while read -r key target; do cmp -s "$key" "$target" || die "Published file differs: $target"; done < targets
"$meter" running || die 'USB meter stopped'
if ! "$meter" enabled; then enabled_meter=1; "$meter" enable; fi
if [ USAGE_ONLY = 1 ]; then sha256sum -cs "$work/policy-before"; else cat speed.json initial.json; fi
done_install=1
cat meter.json
echo 'PASS dashboard registered, live status readable, published file digests matched'
"""
def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--usb-usage-only", action="store_true", help="publish only the passive USB meter and its view")
    args = parser.parse_args()
    SMB=runpy.run_path(str(HERE/'smb-deploy-wired.py'))
    selected = FILES
    if args.usb_usage_only:
        keys = ("panel.html","panel.css","smartwan.js","acl.json","wilko.usage","usb-meter-arm64","usb-meter-init")
        selected = {key: FILES[key] for key in keys}
    with TemporaryDirectory() as d:
        stage=Path(d)
        sources = {name: SRC/name for name in selected}
        sources["usb-meter-init"] = SRC/"usb-usage/service"
        if "balance-engine.sh" in selected:
            sources["balance-engine.sh"] = HERE/"SmartWAN/balance-engine.sh"
        for key, files in (("speed-arm64", [SRC/"speed.go", SRC/"split_compare.go", SRC/"large_download.go"]),
                           ("uplinks-arm64", [HERE/"SmartWAN/uplinks.go"]),
                           ("usb-meter-arm64", [SRC/"usb-usage/meter.go"])):
            if key not in selected:
                continue
            sources[key] = stage/key
            subprocess.run([os.environ.get("GO","go"), "build", "-trimpath", "-ldflags=-s -w -buildid=",
                            "-o", str(sources[key]), *map(str, files)], check=True,
                           env=dict(os.environ, GOOS="linux", GOARCH="arm64", CGO_ENABLED="0", GOTOOLCHAIN="local"))
        bundle=SMB['PLAN']['SUPPORT']['bundle'](sources)
        script=SMB['GUARDS']+'\n'+INSTALL.replace('USAGE_ONLY',str(int(args.usb_usage_only))).replace('TAR_HASH',sha256(bundle).hexdigest()).replace(
            'TARGETS','\n'.join(f'{key} {target}' for key,target in selected.items()))
        reply=SMB['run_step'](SMB['pinned_ssh'](stage),script,bundle)
        sys.stdout.buffer.write(reply.stdout)
        return reply.returncode

if __name__=='__main__':
    sys.exit(main())
