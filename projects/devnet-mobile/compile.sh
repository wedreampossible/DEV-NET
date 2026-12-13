#!/bin/sh
set -eu
umask 077
cd "$(dirname "$0")"

if [ -x "$HOME/.local/share/jdk-21/bin/javac" ]; then
    export JAVA_HOME="$HOME/.local/share/jdk-21"
    export PATH="$JAVA_HOME/bin:$PATH"
fi
if [ -d "$HOME/Android/Sdk/build-tools" ]; then
    bt_dir=$(find "$HOME/Android/Sdk/build-tools" -mindepth 1 -maxdepth 1 -type d | sort -V | tail -n 1)
    if [ -n "$bt_dir" ]; then
        export PATH="$bt_dir:$PATH"
    fi
fi

default_jar="${PREFIX:-/usr}/share/java/android.jar"
if [ ! -r "$default_jar" ] && [ -d "$HOME/Android/Sdk/platforms" ]; then
    sdk_jar=$(find "$HOME/Android/Sdk/platforms" -name "android.jar" | sort -V | tail -n 1)
    if [ -n "$sdk_jar" ]; then
        default_jar="$sdk_jar"
    fi
fi
platform_jar=${ANDROID_JAR:-$default_jar}
default_fw="/system/framework/framework-res.apk"
if [ ! -r "$default_fw" ]; then
    default_fw="$platform_jar"
fi
framework=${ANDROID_FRAMEWORK_APK:-$default_fw}

build="$PWD/build"
default_state="$PWD/.local"
if [ -d "$HOME/.config/devman/android-signing" ]; then
    default_state="$HOME/.config/devman/android-signing"
fi
state=${DEVNET_SIGNING_DIR:-$default_state}
apk="$build/devnet-mobile-0.3.2.apk"
hub_apk="$build/DEV-NET-Mobile.apk"

for tool in java javac jar keytool aapt2 d8 zipalign apksigner python3 flock; do
    command -v "$tool" >/dev/null || { echo "Missing build tool: $tool" >&2; exit 1; }
done
for input in "$platform_jar" "$framework"; do
    [ -r "$input" ] || { echo "Cannot read Android build input: $input" >&2; exit 1; }
done

mkdir -p "$build" "$state"
work=$(mktemp -d "$build/.work.XXXXXX")
trap 'rm -rf "$work"' EXIT
trap 'exit 1' HUP INT TERM
mkdir "$work/classes" "$work/test_classes" "$work/dex"

echo "=== Running JVM Unit Tests (DevNasTunnelTest + DevRouterSelfUpdaterTest) ==="
javac -Xlint:-options --release 11 -classpath "$platform_jar" -d "$work/test_classes" \
    src/com/wilko/devnet/mobile/DashboardUrl.java \
    src/com/wilko/devnet/mobile/DevNasTunnel.java \
    src/com/wilko/devnet/mobile/DevRouterSelfUpdater.java \
    tests/DevNasTunnelTest.java \
    tests/DevRouterSelfUpdaterTest.java
java -cp "$work/test_classes:$platform_jar" com.wilko.devnet.mobile.DevNasTunnelTest
java -cp "$work/test_classes:$platform_jar" com.wilko.devnet.mobile.DevRouterSelfUpdaterTest

python3 dependencies.py "$work/libs"
cp -R assets "$work/assets"
cp -R res "$work/res"

if [ -f "$HOME/.config/devman/fleet-local-overrides.json" ]; then
    python3 - "$HOME/.config/devman/fleet-local-overrides.json" "$work/assets/fleet-defaults.json" "$work/res/xml/network_security_config.xml" <<'PYOVR'
import json, sys, ipaddress
from pathlib import Path
sys.path.insert(0, str(Path("../../tools").resolve()))
from fleet_settings import read_private
src = json.loads(read_private(Path(sys.argv[1])))
out = {
    "dev_nas_ts_fqdn": src.get("dev_nas_ts_fqdn", ""),
    "update_hub_lan_url": src.get("update_hub_lan_url", ""),
    "update_hub_lte_url": src.get("update_hub_lte_url", ""),
    "update_hub_ts_http_url": src.get("update_hub_ts_http_url", ""),
    "aurga_cloud_lan_url": src.get("aurga_cloud_lan_url", ""),
    "aurga_cloud_lte_url": src.get("aurga_cloud_lte_url", ""),
}
Path(sys.argv[2]).write_text(json.dumps(out, indent=2) + "\n", encoding="utf-8")

hosts = ["dev-router.lan", "localhost"]
for k in ("dev_router_lan_ip", "dev_node_lan_ip", "dev_node_ts_ip"):
    v = (src.get(k) or "").strip()
    if v and v not in hosts:
        hosts.append(str(ipaddress.ip_address(v)))
doms = "\n".join(f'        <domain includeSubdomains="true">{h}</domain>' for h in hosts)
nsc = (
    '<?xml version="1.0" encoding="utf-8"?>\n'
    '<network-security-config>\n'
    '    <base-config cleartextTrafficPermitted="false" />\n'
    '    <domain-config cleartextTrafficPermitted="true">\n'
    f'{doms}\n'
    '    </domain-config>\n'
    '</network-security-config>\n'
)
Path(sys.argv[3]).write_text(nsc, encoding="utf-8")
PYOVR
fi

python3 - "$work/assets/devnet-release.json" <<'PYMETA'
import json, sys
from pathlib import Path
from xml.etree import ElementTree
manifest = ElementTree.parse("AndroidManifest.xml").getroot()
android = "{http://schemas.android.com/apk/res/android}"
release = {"package": manifest.get("package"), "code": int(manifest.attrib[android+"versionCode"]),
           "version": manifest.attrib[android+"versionName"]}
Path(sys.argv[1]).write_text(json.dumps(release) + "\n")
PYMETA

python3 ../../tools/fleet_settings.py --mobile "$work/sources"
aapt2 compile --dir "$work/res" -o "$work/resources.zip"
aapt2 link -A "$work/assets" -I "$framework" --manifest AndroidManifest.xml -o "$work/base.apk" "$work/resources.zip"
javac -Xlint:-options --release 11 -classpath "$platform_jar:$work/libs/*" -d "$work/classes" "$work/sources"/*.java
jar --create --file "$work/classes.jar" --date=2000-01-01T00:00:00Z -C "$work/classes" .
d8 --min-api 26 --lib "$platform_jar" --output "$work/dex" "$work/classes.jar" "$work"/libs/*.jar
python3 - "$work/base.apk" "$work/dex" <<'PYTHON'
import sys
from pathlib import Path
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED

with ZipFile(sys.argv[1], "a") as apk:
    dex_files = sorted(Path(sys.argv[2]).glob("classes*.dex"))
    assert any(p.name == "classes.dex" for p in dex_files)
    for dex in dex_files:
        apk.writestr(ZipInfo(dex.name), dex.read_bytes(), compress_type=ZIP_DEFLATED)
PYTHON
zipalign -f 4 "$work/base.apk" "$work/aligned.apk"

# Keep the same local signer across rebuilds.
key="$state/devnet-debug.p12"
(
    flock -x 9
    if [ ! -f "$key" ]; then
        keytool -genkeypair -storetype PKCS12 -keystore "$work/devnet-debug.p12" \
            -storepass android -alias devnet-debug -dname "CN=WILKO DevNet Development" \
            -keyalg RSA -keysize 2048 -validity 10000
        mv "$work/devnet-debug.p12" "$key"
    fi
) 9>"$state/signing.lock"
apksigner sign --ks "$key" --ks-key-alias devnet-debug --ks-pass pass:android \
    --v1-signing-enabled true --v2-signing-enabled true --v3-signing-enabled true \
    --v4-signing-enabled false --out "$work/signed.apk" "$work/aligned.apk"
zipalign -c 4 "$work/signed.apk"
apksigner verify --verbose --print-certs "$work/signed.apk"
chmod 644 "$work/signed.apk"
cp -f "$work/signed.apk" "$hub_apk"
mv -f "$work/signed.apk" "$apk"
sha256sum "$apk" "$hub_apk"
