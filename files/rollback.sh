#!/bin/sh
# Runs independently of the SSH connection. Only our temporary transaction
# may be rolled back. UCI changes are staged until the controller confirms.
work=/tmp/openwrt-awg-apply
cd "$work" || exit 0
[ "$1" = "$(cat owner)" ] || exit 0
mkdir finishing 2>/dev/null || exit 0
for config in network firewall dhcp stubby; do
    if [ -f "$config" ]; then uci -q revert "$config"; fi
done
[ ! -f enabled ] || /etc/init.d/getdomains disable
for daemon in cron stubby; do
    [ ! -f "start_$daemon" ] || "/etc/init.d/$daemon" stop
    [ ! -f "enable_$daemon" ] || "/etc/init.d/$daemon" disable
done
while read -r label dest; do
    if [ -e "$label.old" ]; then
        cp -p "$label.old" "$dest"
    else
        rm -f "$dest"
    fi
done < restore
[ ! -f added_route ] || ip -4 route del default dev awg0 table 99
[ ! -f network ] || ubus call network reload
[ ! -f restore_guard ] || ip -4 route add prohibit default table 99 metric 100
if [ -f firewall ] || [ -f policy ] || [ -f prefixes_changed ]; then /etc/init.d/firewall reload; fi
[ ! -f stubby ] || [ -f start_stubby ] || /etc/init.d/stubby restart
[ ! -f cron_changed ] || /etc/init.d/cron restart
if [ -f dhcp ] || [ -f domains_saved ]; then /etc/init.d/dnsmasq restart; fi
logger -t openwrt-awg "Reverted unconfirmed domain routing changes"
mv "$work" "$work.rolled-back-$1"
