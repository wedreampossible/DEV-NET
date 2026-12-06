#!/bin/sh
# Proposed offline policy builder. Output is a new file of candidate bytes.
# The caller owns any separate metadata, validation and publication procedure.
set -eu
umask 077
export LC_ALL=C
uci_bin=${UCI_BIN:-uci}
die() { printf '%s\n' "$*" >&2; exit 1; }

case "${1:-}:$#" in build:3|verify:2) ;; *) die 'Usage: policy.sh build PASSIVE NEW_FILE | verify FILE';; esac
mode=$1
case "$2" in /*) input=$2;; *) input=$PWD/$2;; esac
[ -f "$input" ] && [ ! -L "$input" ] || die 'Expected regular input file'
if [ "$mode" = build ]; then
    case "$3" in /*) output=$3;; *) output=$PWD/$3;; esac
    [ ! -e "$output" ] && [ ! -L "$output" ] || die 'Output already exists'
fi

# UCI separates tuple components on dots and "=". Absolute private package
# paths, without either character, use the external file loader. That loader
# sets has_delta=false, bypassing overrides AND every ambient delta path.
# -t alone would retain the default /tmp/.uci lookup for named packages.
root=$(mktemp -d /tmp/wilkoPolicyXXXXXX)
out_tmp=
cleanup() {
    if [ -n "$out_tmp" ]; then rm -f "$out_tmp"; fi
    rm -rf "$root"
}
trap cleanup EXIT
trap 'exit 1' HUP INT TERM

p1=04e65c18-43da-46c3-91c3-8e09e1344fc8
p2=3907d375-a57b-4b1c-9eaa-b600c1f13d85
p3=8f5a6e7f-30cb-45cb-a3fe-a4be34ddeb82

# These paths belong to a single new context. Each UCI invocation is a new
# process. Empty -C and -t directories also keep default-file operations local.
context() {
    ctx=$root/$1
    mkdir "$ctx" "$ctx/base" "$ctx/overrides" "$ctx/deltas"
    file=$ctx/base/fstab
    cp "$2" "$file"
    cmp -s "$2" "$file" || die 'Private copy differs from supplied bytes'
}
uci_private() {
    "$uci_bin" -s -N -c "$ctx/base" -C "$ctx/overrides" -t "$ctx/deltas" "$@"
}

# Compare the entire parsed policy. Distinct record types preserve UCI option
# versus list semantics. Sorting permits reorderings of sections and options.
# The section type/name and uuid together identify the three anonymous entries.
signature() {
    awk '
    function emit(    key,i) {
        if (!section) return
        key=section "|" uuid
        print key
        for(i=1;i<=n;i++) print key "|" fields[i]
        n=0; uuid=""
    }
    NF==0 {next}
    $0=="package fstab" && !header && !section {header=1;next}
    $1=="config" && (NF==2 || NF==3) && header {emit();section=$0;next}
    $1=="option" && NF==3 && section {
        fields[++n]=$2 " " $3
        if ($2=="uuid") uuid=$3
        next
    }
    {bad=1;exit 1}
    END {if (bad || !header || !section) exit 1; emit()}' "$1" > "$ctx/records" ||
        die 'Invalid policy shape or non-scalar option'
    sort "$ctx/records" > "$2"
}

# This allowlist also rejects extra selectors/options, enabled competing
# sections, duplicate anonymous sections and changes to reserved p1 or p3.
check_policy() {
    want=$1
    auto=1
    if [ "$want" = active ]; then auto=0; fi
    cat > "$ctx/model" <<EOF
package fstab
config global
    option anon_swap '0'
    option anon_mount '0'
    option auto_swap '$auto'
    option auto_mount '$auto'
    option delay_root '5'
    option check_fs '0'
config swap
    option uuid '$p1'
    option enabled '0'
config mount
    option uuid '$p2'
    option target '/mnt/mmcblk0p2'
    option enabled '0'
config mount
    option uuid '$p3'
    option target '/mnt/mmcblk0p3'
    option enabled '0'
EOF
    if [ "$want" = active ]; then
        cat >> "$ctx/model" <<EOF
config mount 'wilko_extroot'
    option uuid '$p2'
    option target '/overlay'
    option enabled '1'
config mount 'wilko_rwm'
    option device '/dev/ubi0_2'
    option target '/rwm'
    option enabled '1'
EOF
    fi
    signature "$ctx/model" "$ctx/want"
    uci_private export "$file" > "$ctx/export" || die 'Failed to parse serialized bytes'
    signature "$ctx/export" "$ctx/got"
    cmp -s "$ctx/want" "$ctx/got" || die "Serialized $want policy mismatch"
}

context read "$input"
if [ "$mode" = verify ]; then
    check_policy active
    printf '%s\n' 'Verified serialized active policy'
    exit 0
fi
check_policy passive
context write "$file"
# Every set resolves an absolute tuple on the private copy. On this UCI
# revision, save on an external file serializes immediately. The explicit
# commit also runs without the -P no-commit flag.
uci_private set "$file.@global[0].auto_swap=0"
uci_private set "$file.@global[0].auto_mount=0"
uci_private set "$file.wilko_extroot=mount"
uci_private set "$file.wilko_extroot.uuid=$p2"
uci_private set "$file.wilko_extroot.target=/overlay"
uci_private set "$file.wilko_extroot.enabled=1"
uci_private set "$file.wilko_rwm=mount"
uci_private set "$file.wilko_rwm.device=/dev/ubi0_2"
uci_private set "$file.wilko_rwm.target=/rwm"
uci_private set "$file.wilko_rwm.enabled=1"
uci_private commit "$file"

old=$(sha256sum "$root/read/base/fstab")
new=$(sha256sum "$file")
[ "${old%% *}" != "${new%% *}" ] || die 'Serialized digest still matches passive baseline'
context final "$file"
check_policy active
# Publish only an explicitly new output pathname. A same-directory hard link
# gives atomic no-clobber behavior and works when the caller is on another fs.
out_tmp=$(mktemp "$(dirname "$output")/.round007-policy.XXXXXX")
cat "$file" > "$out_tmp"
cmp -s "$out_tmp" "$file" || die 'Output bytes differ from validated candidate'
ln -T "$out_tmp" "$output" || die 'Cannot create new output'
printf 'Verified candidate SHA256 %s\n' "${new%% *}"
