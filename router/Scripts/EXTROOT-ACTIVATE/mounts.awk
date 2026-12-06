# Parse Linux mountinfo. Return a tuple identifying the four fixed mounts and
# the current p2 mount. Pin the tuple for the lifetime of the operation.
function option(list, name) { return index("," list ",", "," name ",") != 0 }
function mode_ok(list, mode) {
    return option(list, mode) && !option(list, mode == "ro" ? "rw" : "ro")
}
function fixed_path(t) { return t == "/" || t == "/overlay" || t == "/tmp" || t == "/rom" }
function invalid() { bad=1 }
{
    sep=7
    while (sep<=NF && $sep!="-") sep++
    if (sep+3 != NF || $1 !~ /^[0-9]+$/ || $2 !~ /^[0-9]+$/ ||
        $3 !~ /^[0-9]+:[0-9]+$/ || ids[$1]++) { invalid(); next }
    t=$5; type=$(sep+1); src=$(sep+2); super=$(sep+3)
    devices[$3]++
    if (fixed_path(t)) {
        count[t]++; token[t]=$1 ":" $2 ":" $3; fsdev[t]=$3; id[t]=$1
        if ($4!="/") invalid()
        if (t=="/") {
            if (type!="overlay" || src!="overlayfs:/overlay" || !mode_ok($6,"rw") ||
                !mode_ok(super,"rw") || !option(super,"lowerdir=/") ||
                !option(super,"upperdir=/overlay/upper") || !option(super,"workdir=/overlay/work"))
                invalid()
        }
        if (t=="/overlay" && (type!="ubifs" || src!="/dev/ubi0_2" ||
            !mode_ok($6,"rw") || !mode_ok(super,"rw"))) invalid()
        if (t=="/tmp" && (type!="tmpfs" || src!="tmpfs" ||
            !mode_ok($6,"rw") || !mode_ok(super,"rw"))) invalid()
        if (t=="/rom" && (type!="squashfs" || src!="/dev/root" ||
            !mode_ok($6,"ro") || !mode_ok(super,"ro"))) invalid()
    }
    if ((src=="/dev/ubi0_2" && t!="/overlay") ||
        t ~ /^\/(overlay\/|etc(\/|$)|rom\/|rwm(\/|$))/ ||
        t ~ /^\/tmp\/wilko-r009-release(\/|$)/ ||
        (t ~ /^\/tmp\/wilko-r009-work(\/|$)/ && t!=mp)) invalid()
    if ($3=="179:0" || $3=="179:1" || $3=="179:3" ||
        src ~ /^\/dev\/mmcblk0(p1|p3)?$/) invalid()
    if (t==mp || $3=="179:2" || src=="/dev/mmcblk0p2") {
        hits++
        if (state=="none" || t!=mp || $3!="179:2" || $4!="/" || type!="ext4" ||
            src!="/dev/mmcblk0p2" || !mode_ok($6,state) || !mode_ok(super,state)) invalid()
        if (state=="ro" && !option(super,"noload") && !option(super,"norecovery")) invalid()
        if (state=="rw" && (option(super,"noload") || option(super,"norecovery"))) invalid()
        mounted=$1; parent=$2
    }
}
END {
    for (i=1;i<=4;i++) {
        t=(i==1 ? "/" : i==2 ? "/overlay" : i==3 ? "/tmp" : "/rom")
        if (count[t]!=1 || devices[fsdev[t]]!=1) invalid()
    }
    if (hits!=(state=="none" ? 0 : 1) || (hits && parent!=id["/tmp"])) invalid()
    if (bad) exit 1
    print token["/"] "," token["/overlay"] "," token["/tmp"] "," token["/rom"], (hits ? mounted : "-")
}
