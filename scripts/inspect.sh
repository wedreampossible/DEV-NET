#!/data/data/com.termux/files/usr/bin/bash

echo "===================================="
echo " WILKO DEVNET MOBILE v0.1"
echo "===================================="

echo
echo "=== DEVICE INFORMATION ==="
getprop ro.product.model
getprop ro.build.version.release
uname -m
uname -r

echo
echo "=== MEMORY ==="
head -n 5 /proc/meminfo

echo
echo "=== STORAGE ==="
df -h "$HOME"

echo
echo "=== DEVELOPMENT TOOLS ==="
for tool in ssh curl python git nethunter nh su; do
    if command -v "$tool" >/dev/null 2>&1; then
        echo "$tool: AVAILABLE"
    else
        echo "$tool: NOT FOUND"
    fi
done

probe() {
    NAME="$1"
    HOST="$2"
    PORT="$3"

    printf '%s (%s:%s): ' "$NAME" "$HOST" "$PORT"

    if timeout 5 bash -c \
        'exec 3<>/dev/tcp/$1/$2' \
        _ "$HOST" "$PORT" 2>/dev/null; then
        echo "REACHABLE"
    else
        echo "NOT REACHABLE"
    fi
}

echo
echo "=== DEVNET CONNECTIVITY ==="

if [ -n "${DEVNET_ROUTER_HOST:-}" ]; then
    probe "Router SSH" "$DEVNET_ROUTER_HOST" "${DEVNET_ROUTER_SSH_PORT:-2222}"
    probe "Router dashboard" "$DEVNET_ROUTER_HOST" "${DEVNET_DASHBOARD_PORT:-8443}"
    curl --noproxy '*' --connect-timeout 5 --max-time 10 -sS -o /dev/null \
        -w 'Dashboard HTTPS status: %{http_code}\n' \
        "https://$DEVNET_ROUTER_HOST:${DEVNET_DASHBOARD_PORT:-8443}/smartwan/"
fi
if [ -n "${DEVNET_LAPTOP_HOST:-}" ]; then
    probe "Laptop SSH" "$DEVNET_LAPTOP_HOST" "${DEVNET_LAPTOP_SSH_PORT:-22}"
fi
