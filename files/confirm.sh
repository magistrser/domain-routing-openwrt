work=/tmp/openwrt-awg-apply
cd "$work" || exit 1
[ "$transaction" = "$(cat owner)" ]
committing=0
abort() {
    if [ "$committing" = 1 ]; then rmdir finishing; fi
    sh rollback "$transaction" >/dev/null 2>&1 || :
}
trap abort EXIT
echo 'STEP checking WAN and firewall'
ip -4 route show default | grep -qv 'dev awg0'
nft -t list set inet fw4 vpn_domains | grep -q 'ipv4_addr'
nft -t list set inet fw4 vpn_extra4 | grep -q 'ipv4_addr'
for proto in tcp udp; do
    nft list chain inet fw4 awg_dns | grep -q "$proto dport 53.*redirect to :53"
done
/etc/init.d/cron running
echo 'STEP checking DNS'
/etc/init.d/dnsmasq running
/etc/init.d/stubby running
nslookup -type=A github.com 127.0.0.1 | grep -Eq '^Address: [0-9]+(\.[0-9]+){3}$'
echo 'STEP checking watchdog'
attempt=0
until /usr/sbin/awg-watchdog --check; do
    [ "$attempt" -lt 3 ] || exit 1
    attempt=$((attempt+1))
    sleep 2
done
mkdir finishing
committing=1
if [ -f retire_guard ]; then
    echo 'STEP retiring legacy route'
    touch restore_guard
    ip -4 route del prohibit default table 99 metric 100
fi
echo 'STEP committing managed UCI sections'
for config in network firewall dhcp stubby; do
    if [ -f "$config" ]; then uci commit "$config"; fi
done
trap - EXIT
if [ -f changed ]; then status=CHANGED; else status=UNCHANGED; fi
cd /
mv "$work" "$work.confirmed-$transaction"
cd "$work.confirmed-$transaction" || exit 1
rmdir finishing
# This private directory only contains backups and transaction markers.
rm -f -- ./*
cd /
rmdir "$work.confirmed-$transaction"
echo "$status"
