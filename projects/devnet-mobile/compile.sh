#!/bin/sh
set -eu
umask 077
cd "$(dirname "$0")"
sdk_root=${ANDROID_SDK_ROOT:-${ANDROID_HOME:-"$HOME/Android/Sdk"}}
for bt in "$sdk_root/build-tools/34.0.0" "$sdk_root/build-tools/35.0.0"; do
    [ -d "$bt" ] && PATH="$bt:$PATH"
done
export PATH
default_jar=${PREFIX:-/usr}/share/java/android.jar
for candidate in "$sdk_root/platforms/android-35/android.jar" "$sdk_root/platforms/android-34/android.jar"; do
    if [ -r "$candidate" ]; then
        default_jar="$candidate"
        break
    fi
done
platform_jar=${ANDROID_JAR:-"$default_jar"}
default_framework=/system/framework/framework-res.apk
[ -r "$default_framework" ] || default_framework="$platform_jar"
framework=${ANDROID_FRAMEWORK_APK:-"$default_framework"}
build="$PWD/build"
state=${DEVNET_SIGNING_DIR:-"$PWD/.local"}
apk="$build/devnet-mobile-0.3.0.apk"

for tool in javac jar keytool aapt2 d8 zipalign apksigner python3 flock; do
    command -v "$tool" >/dev/null || { echo "Missing build tool: $tool" >&2; exit 1; }
done
for input in "$platform_jar" "$framework"; do
    [ -r "$input" ] || { echo "Cannot read Android build input: $input" >&2; exit 1; }
done

mkdir -p "$build" "$state"
work=$(mktemp -d "$build/.work.XXXXXX")
trap 'rm -rf "$work"' EXIT
trap 'exit 1' HUP INT TERM
mkdir "$work/classes" "$work/dex"

python3 dependencies.py "$work/libs"
cp -R assets "$work/assets"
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
aapt2 compile --dir res -o "$work/resources.zip"
aapt2 link -A "$work/assets" -I "$framework" --manifest AndroidManifest.xml -o "$work/base.apk" "$work/resources.zip"
javac -Xlint:-options --release 11 -classpath "$platform_jar:$work/libs/*" -d "$work/classes" src/com/wilko/devnet/mobile/*.java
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

# Keep the same local debug signer across rebuilds.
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
    --v4-signing-enabled false --out "$work/signed.apk" "$work/aligned.apk"
zipalign -c 4 "$work/signed.apk"
apksigner verify --verbose --print-certs "$work/signed.apk"
chmod 644 "$work/signed.apk"
mv -f "$work/signed.apk" "$apk"
sha256sum "$apk"
