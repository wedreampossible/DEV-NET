#!/bin/sh
# Run on the router from a private directory containing extroot-common.sh.
# Requires the reviewed sibling packages directory and separate installation approval.
set -eu
. "$(dirname "$0")/extroot-common.sh"
[ "$#" = 1 ] && [ "$1" = --install ] || die "Expected --install"
check_router
check_internal
check_card
check_card_unmounted
check_passive_fstab

bundle=$(cd "$(dirname "$0")/packages" && pwd -P) || die "Package bundle unavailable"
scratch=$(mktemp -d /tmp/wilko-apk.XXXXXX)
trap 'rm -rf "$scratch"' EXIT
trap 'exit 1' HUP INT TERM
cat > "$scratch/sha256" <<'SUMS'
c74416e8a402a9ad68df04f0cd0649a9adf7660fd42310f27146876317753291  target/block-mount-2026.05.23~16718b6e-r1.apk
5f2ff1de546da932b894945302b2cc6590aecefd9fd9f03eecda09862e144518  target/packages.adb
f5d35b90c73803f8dc297ca408a5660c362d7eb972dca94e89d884e376524c1a  base/libpopt0-1.19-r1.apk
4650bf591a61f8e7234a18b8f16baa302d6d2fb3f29dd764468904c38012d4ba  base/packages.adb
b15f970344b07c13658b38b19b30deea03a10926fe20398dbf7306c6bc0313b9  packages/libacl-2.3.2-r2.apk
6822a23d661d79e0861d1f3ee6bff9e69659dd7b9123131a60f765a9c10a387b  packages/libattr-2.5.2-r3.apk
7efb824c3f8a670fb3f652e55adde7d00e58f846b853032fa0f887e850b7a809  packages/packages.adb
82f43beff728785f0cfadfac0cbba0eb21dda12a49f12b806a688cfe137662ea  packages/rsync-3.5.2-r1.apk
SUMS
# Copy only approved artifacts into private RAM. The same digest-pinned
# snapshot feeds both APK operations. APK independently verifies index trust.
mkdir "$scratch/target" "$scratch/base" "$scratch/packages"
while read -r digest artifact; do
    [ -f "$bundle/$artifact" ] || die "Missing $artifact"
    cp "$bundle/$artifact" "$scratch/$artifact"
done < "$scratch/sha256"
(cd "$scratch" && sha256sum -c sha256) || die "Bundle integrity mismatch"
for feed in target base packages; do
    apk --network=no --logfile=no verify "$scratch/$feed/packages.adb" || die "Untrusted $feed index"
    printf '%s\n' "$scratch/$feed/packages.adb" >> "$scratch/feeds"
done
cat > "$scratch/plan" <<'PLAN'
block-mount 2026.05.23~16718b6e-r1
libacl 2.3.2-r2
libattr 2.5.2-r3
libpopt0 1.19-r1
rsync 3.5.2-r1
PLAN
# Compare every reviewed package. Match the complete solver action set, including
# indirect changes to already installed packages. A partial run needs review.
set -- block-mount rsync
available=$(df -Pk /overlay | awk 'END {print $4}')
[ "$available" -ge 4096 ] || die "Less than 4 MiB internal headroom"
apk_release() {
    apk --repositories-file "$scratch/feeds" --network=no --cache=no \
        --interactive=no --progress=no "$@"
}
apk_release --logfile=no add --simulate "$@" > "$scratch/simulation" 2>&1 ||
    { cat "$scratch/simulation" >&2; die "Simulation failed"; }
cat "$scratch/simulation"
awk '/^\(/ {
        if ($2!="Installing" || NF!=4 || $4!~/^\(.*\)$/) exit 1
        gsub(/[()]/, "", $4); print $3, $4
     }' "$scratch/simulation" > "$scratch/actions" || die "Unexpected transaction"
sort "$scratch/actions" > "$scratch/actual"
cmp -s "$scratch/plan" "$scratch/actual" || die "Solver plan differs from approved five-package closure"

# A prior policy may have been added since preflight. Save it separately
# before running package hooks. Fresh package defaults are examined below.
before=/etc/wilko-prereq-backup
[ ! -e "$before" ] && [ ! -L "$before" ] || die "Prior prerequisite record exists"
mkdir "$before"
if [ -f /etc/config/fstab ]; then
    cp -p /etc/config/fstab "$before/fstab.before"
    cmp -s /etc/config/fstab "$before/fstab.before" || die "Pre-install backup verification failed"
else
    : > "$before/fstab.absent"
fi
sync
note "Installing the reviewed five-package closure on internal UBIFS"
apk_release add "$@"
if [ -f "$before/fstab.before" ]; then
    cmp -s "$before/fstab.before" /etc/config/fstab || die "Pre-existing fstab changed; inspect backup"
fi
while read -r pkg version; do
    apk_release info -e "$pkg=$version" >/dev/null || die "Installed version differs from plan"
done < "$scratch/plan"
[ -x /sbin/block ] && command -v rsync >/dev/null || die "Required binaries missing"
check_internal
check_card_unmounted
check_passive_fstab
check_router
df -Pk /overlay
note "Prerequisite installation verified. Staging requires a separate decision."
