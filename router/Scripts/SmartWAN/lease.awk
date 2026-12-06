# First four lines come from the lease hook. Remaining lines are main-table IPv4 routes.
function number(s, a,n,i,v) {
    n=split(s,a,".")
    if (n!=4) return -1
    v=0
    for (i=1;i<=4;i++) {
        if (a[i] !~ /^[0-9]+$/ || length(a[i])>3 || (length(a[i])>1 && substr(a[i],1,1)=="0") || a[i]>255) return -1
        v=v*256+a[i]
    }
    return v
}
function overlaps(s, a,b,w,lo,k) {
    split(s,a,"/"); b=number(a[1]); if (b<0) return 0
    w=1; for (k=(a[2]=="" ? 32 : a[2]); k<32; k++) w*=2; lo=int(b/w)*w
    return first<lo+w && lo<first+size
}
NR==1 { address=$0; addr=number(address); next }
NR==2 {
    m=number($0); size=4294967296-m
    prefix=32
    for (n=1; n<size; n*=2) prefix--
    if (m<0 || n!=size || prefix<1 || prefix>30) bad=1
    first=int(addr/size)*size
    next
}
NR==3 {
    gateway=$1; gw=number(gateway)
    if (NF!=1 || gw<=first || gw>=first+size-1 || addr<=first || addr>=first+size-1 || gw==addr) bad=1
    next
}
NR==4 {
    for (i=1;i<=NF;i++) {
        if (number($i)<0) {bad=1; break}
        dns=dns (i==1 ? "" : ",") "\"" $i "\""
    }
    next
}
$1!="default" && $0 !~ / dev usb0( |$)/ {
    cidr=($1 ~ /^[0-9]/ ? $1 : $2)
    if (overlaps(cidr)) bad=1
}
END {
    if (NR<4 || bad || overlaps("198.51.100.0/24") || overlaps("192.0.2.0/24") || overlaps("203.0.113.0/24") || overlaps("0.0.0.0/8") || overlaps("127.0.0.0/8") || overlaps("169.254.0.0/16") || overlaps(sprintf("%d.%d.0.0/10",100,64)) || overlaps("224.0.0.0/3")) exit 1
    printf "{\"name\":\"wilko_usb\",\"proto\":\"static\",\"device\":\"usb0\",\"ipaddr\":[\"%s/%d\"],\"gateway\":\"%s\",\"dns\":[%s],\"dns_metric\":200,\"metric\":200,\"delegate\":false}\n",address,prefix,gateway,dns
}
