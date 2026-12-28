work=/tmp/openwrt-awg-apply
cd "$work"
[ "$transaction" = "$(cat owner)" ]
committing=0
abort() {
    if [ "$committing" = 1 ]; then rmdir finishing; fi
    sh rollback "$transaction" >/dev/null 2>&1 || :
}
trap abort EXIT
echo 'STEP checking routes'
ip -4 rule show | grep -Eq '^100:.*fwmark 0x1 lookup vpn'
ip -4 route show table vpn | grep -q '^default dev awg0'
ip -4 route show default | grep -qv 'dev awg0'
nft -t list set inet fw4 vpn_domains | grep -q 'ipv4_addr'
nft -t list set inet fw4 vpn_extra4 | grep -q 'ipv4_addr'
nft list chain inet fw4 mangle_prerouting | grep -Eq '@vpn_extra4.*mark set (0x0*1|1) '
nft list chain inet fw4 mangle_prerouting | grep -Eq '@vpn_domains.*mark set (0x0*1|1) '
echo 'STEP checking DNS'
/etc/init.d/dnsmasq running
/etc/init.d/stubby running
nslookup -type=A github.com 127.0.0.1 | grep -Eq '^Address: [0-9]+(\.[0-9]+){3}$'
echo 'STEP checking handshake'
attempt=0
until awg show awg0 latest-handshakes | awk -v t="$(date +%s)" '$2 > 0 && t >= $2 && t-$2 < 240 {ok=1} END{exit !ok}'; do
    [ "$attempt" -lt 15 ] || exit 1
    attempt=$((attempt+1))
    sleep 2
done
echo 'STEP committing managed UCI sections'
mkdir finishing
committing=1
for config in network firewall dhcp; do
    if [ -f "$config" ]; then uci commit "$config"; fi
done
trap - EXIT
if [ -f changed ]; then status=CHANGED; else status=UNCHANGED; fi
cd /
mv "$work" "$work.confirmed-$transaction"
cd "$work.confirmed-$transaction"
rmdir finishing
# This private directory only contains backups and transaction markers.
rm -f -- ./*
cd /
rmdir "$work.confirmed-$transaction"
echo "$status"
