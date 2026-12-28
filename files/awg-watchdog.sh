#!/bin/sh
set -eu
umask 077
state=/tmp/awg-watchdog
pending=/tmp/openwrt-awg-apply
threshold=3
cooldown=600

has_guard() {
    ip -4 route show table 99 2>/dev/null | grep -Eq '^prohibit default metric 100[[:space:]]*$'
}

ensure_guard() {
    # This route has no device, so removing awg0 cannot remove the fallback.
    has_guard || ip -4 route add prohibit default table 99 metric 100 || has_guard
}

health() {
    fault=policy
    ip -4 rule show | grep -Eq '^100:.*fwmark 0x1 lookup (vpn|99)$' || return 1
    marks=$(nft list chain inet fw4 mangle_prerouting) || return 1
    for target in vpn_domains vpn_extra4; do
        echo "$marks" | grep -Eq "@$target.*mark set (0x0*1|1)( |$)" || return 1
    done
    guard=$(nft list chain inet fw4 awg_guard) || return 1
    for target in vpn_domains vpn_extra4; do
        echo "$guard" | grep -q "@$target.*drop" || return 1
    done
    fault=guard
    has_guard || return 1
    fault=route
    ip -4 route show table vpn | grep -q '^default dev awg0' || return 1
    fault=connectivity
    ping -q -I awg0 -c 1 -W 2 1.1.1.1 >/dev/null 2>&1 ||
        ping -q -I awg0 -c 1 -W 2 8.8.8.8 >/dev/null 2>&1 ||
        curl -qfsS -4 --interface 'if!awg0' --max-time 5 https://1.1.1.1/ >/dev/null 2>&1 ||
        return 1
    fault=handshake
    # Read the clock after the peer snapshot, even across a second boundary.
    last=$(awg show awg0 latest-handshakes | awk 'NR == 1 {print $2}')
    case "$last" in ''|*[!0-9]*) return 1 ;; esac
    now=$(date +%s) || return 1
    [ "$last" -gt 0 ] && [ "$now" -ge "$last" ] && [ "$((now-last))" -lt 240 ]
}

case "${1:-}" in
    --ensure-guard) ensure_guard; exit 0 ;;
    --check)
        health || { echo "Failed: $fault" >&2; exit 1; }
        /etc/init.d/getdomains check || { echo "Failed: IPv4 prefixes" >&2; exit 1; }
        exit 0 ;;
    "") ;;
    *) exit 2 ;;
esac
[ ! -e "$pending" ] || exit 0
exec 9>"$state.lock"
flock -n 9 || exit 0
ensure_guard || { logger -t awg-watchdog "Cannot install route guard"; exit 1; }
if ! /etc/init.d/getdomains repair; then
    logger -t awg-watchdog "Cannot restore VPN prefixes from cache"
fi
failures=0
next=0
if [ -s "$state" ]; then read -r failures next < "$state"; fi
save() {
    echo "$failures $next" > "$state.new"
    mv "$state.new" "$state"
}

if health; then
    if [ "$failures" -gt 0 ]; then
        logger -t awg-watchdog "awg0 healthy again"
        failures=0
        save
    fi
    exit 0
fi
# Cycling a healthy tunnel cannot fix a missing firewall rule or WAN.
if [ "$fault" = policy ] || [ "$fault" = guard ] || ! ip -4 route show default | grep -qv 'dev awg0'; then
    logger -t awg-watchdog "Check policy or WAN before recovery ($fault)"
    failures=0
    save
    exit 1
fi
failures=$((failures+1))
save
[ "$failures" -ge "$threshold" ] || exit 1
now=$(cut -d. -f1 /proc/uptime)
[ "$now" -ge "$next" ] && [ ! -e "$pending" ] || exit 1
next=$((now+cooldown))
failures=0
save
logger -t awg-watchdog "Restarting awg0 after repeated $fault failure"
ubus call network.interface.awg0 down || :
ubus call network.interface.awg0 up
