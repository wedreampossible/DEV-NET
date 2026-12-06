#!/bin/sh
# fsops calls this after preparing and flushing a temporary, before rename.
set -eu
umask 077
export LC_ALL=C PATH=/usr/sbin:/usr/bin:/sbin:/bin UCI_BIN=/sbin/uci
. /tmp/wilko-r009-release/guards.sh
. /tmp/wilko-r009-release/reconcile-lib.sh
[ "$#" = 1 ] || r009_stop 'invalid prepublication call'
case "$R009_PHASE" in I1|E1|E2|E3|I2|I3) ;; *) r009_stop 'unknown publication phase';; esac
if [ "$1" = --mount-only ]; then
    g_paths "$R009_MODE"
    exit 0
fi
tmp=$1
case "$R009_PHASE" in
    I1|I2|I3) side=I; root=; skip=$R009_INTERNAL/upper$tmp ;;
    E1|E2|E3) side=E; root=$R009_EXTERNAL; skip=$tmp ;;
    *) r009_stop 'unrecognized publication' ;;
esac
case "$R009_PHASE" in
    I1|E1) parent=$root/$R009_R; kind=archive ;;
    I2|E2) parent=$root/$R009_R; kind=file ;;
    I3|E3) parent=$root/etc/config; kind=file ;;
esac
[ "${tmp%/*}" = "$parent" ] || r009_stop 'unexpected preparation directory'
case "${tmp##*/}" in .r009-"$kind"-??????) ;; *) r009_stop 'unexpected preparation name';; esac
r009_gate
for store in I E; do
    if [ "$store" = E ] && [ "$R009_MODE" = none ]; then continue; fi
    if [ "$store" = "$side" ]; then
        r009_scan "$store" "$R009_WORK/pre.$store" "$skip"
        "$R009_RELEASE/fsops" prepublish "$R009_WORK/$store.last" "$R009_WORK/pre.$store" "$R009_PHASE"
    else
        r009_scan "$store" "$R009_WORK/pre.$store"
        "$R009_RELEASE/fsops" stable "$R009_WORK/$store.last" "$R009_WORK/pre.$store"
    fi
done
case "$R009_PHASE" in
    I1|E1)
        for name in $R009_NAMES; do
            r009_do cmp -s "$tmp/$name" "$R009_WORK/originals/$name" || r009_stop 'prepared archive bytes'
            r009_do "$R009_RELEASE/fsops" same "$parent/$name" "$tmp/$name"
        done ;;
    I2|E2)
        r009_do cmp -s "$tmp" "$R009_WORK/active.line" || r009_stop 'prepared staged checksum' ;;
    I3|E3)
        r009_do cmp -s "$tmp" "$R009_WORK/candidate" || r009_stop 'prepared candidate bytes'
        r009_do sh "$R009_RELEASE/policy.sh" verify "$tmp" ;;
esac
# Pin the exact bytes used by the transaction independently of the disposable
# UCI context. Reconfirm the current mount epoch just before returning to C.
[ "$(r009_digest "$R009_WORK/candidate")" = "$R009_N" ] || r009_stop 'candidate changed'
g_paths "$R009_MODE"
