# Invoked via SSH stdin. Do not enable tracing here.
work=/tmp/openwrt-awg-apply
plan=PLAN
step() { echo "STEP $*"; }
fail() { step "$*"; exit 1; }

# Only compare a single option. Never export the network configuration.
# Missing options are normal on a fresh installation. Verify package
# readability separately before staging edits.
get() { uci -q get "$1" || return 0; }
note_change() {
    case " $plan " in
        *" $1 "*) ;;
        *) plan="$plan $1" ;;
    esac
    if [ "$check" = 0 ]; then
        touch "$work/changed" "$work/$1"
    fi
}

put() {
    [ "$(get "$1")" != "$2" ] || return 0
    note_change "${1%%.*}"
    [ "$check" = 0 ] || return 0
    # Values here are constants or validated AWG fields. Keep keys off argv.
    if [ "${3:-scalar}" = list ]; then
        unset_option "$1"
        printf "add_list %s='%s'\n" "$1" "$2" | uci -q batch
    else
        printf "set %s='%s'\n" "$1" "$2" | uci -q batch
    fi
    [ "$(get "$1")" = "$2" ]
}

unset_option() {
    [ -n "$(get "$1")" ] || return 0
    note_change "${1%%.*}"
    if [ "$check" = 0 ]; then uci -q delete "$1"; fi
}

# Resolve both anonymous and named UCI sections, without relying on fixed indices.
section() {
    step "section $3"
    cfg="$1"; type="$2"; name="$3"; id=""; i=0
    while uci -q get "$cfg.@${type}[$i]" >/dev/null; do
        if [ "$(get "$cfg.@${type}[$i].name")" = "$name" ]; then
            [ -z "$id" ] || fail "duplicate $name"
            id="@${type}[$i]"
        fi
        i=$((i+1))
    done
    if [ -z "$id" ]; then
        id="droute_$(echo "$name" | tr - _)"
        [ -z "$(get "$cfg.$id")" ] || fail "section collision $name"
        put "$cfg.$id" "$type"
        put "$cfg.$id.name" "$name"
    fi
    target="$cfg.$id"
}

use_existing() {
    [ "$(get network.awg0.proto)" = amneziawg ] || fail "missing awg0"
    [ -n "$(get 'network.@amneziawg_awg0[0]')" ] || fail "missing peer"
    [ "$(get 'network.@amneziawg_awg0[0].route_allowed_ips')" != 1 ] || fail "automatic default route"
    [ "$(get 'network.@amneziawg_awg0[0].allowed_ips')" = 0.0.0.0/0 ] || fail "expected IPv4 peer"
    ip link show dev awg0 >/dev/null || fail "awg0 down"
}

configure_client() {
    put network.awg0 interface
    put network.awg0.proto amneziawg
    peer='@amneziawg_awg0[0]'
    if [ -z "$(get "network.$peer")" ]; then
        peer=droute_awg_peer
        [ -z "$(get "network.$peer")" ] || fail "peer collision"
        put "network.$peer" amneziawg_awg0
        put "network.$peer.name" awg0_client
    fi
}

apply_profile() {
    :
    # MANAGED_PROFILE
}

# PACKAGES

preflight() {
    step prerequisites
    [ "$(id -u)" = 0 ] || fail "root access required"
    for cmd in uci ubus fw4 nft ip awg flock sha256sum cmp mktemp crontab ping; do
        command -v "$cmd" >/dev/null || fail "missing $cmd"
    done
    test -f /lib/netifd/proto/amneziawg.sh || fail "missing AWG protocol"
    if [ "$mode" = config ]; then
        for opt in jc jmin jmax s1 s2 h1 h2 h3 h4; do
            grep -q "awg_$opt" /lib/netifd/proto/amneziawg.sh || fail "unsupported AWG driver"
        done
    fi
    for package in network firewall dhcp; do
        uci -q show "$package" >/dev/null || fail "cannot read $package"
    done
    pending=$(uci -q changes) || fail "cannot check pending changes"
    [ -z "$pending" ] || fail "uncommitted UCI changes"
    [ ! -e "$work" ] || fail "pending rollback"
    [ -n "$(get 'dhcp.@dnsmasq[0]')" ] && [ -z "$(get 'dhcp.@dnsmasq[1]')" ] || fail "expected one dnsmasq"
    [ -n "$(get network.lan)" ] && [ -n "$(get network.wan)" ] || fail "expected lan and wan"
    [ -d /etc/nftables.d ] || fail "missing fw4 include directory"
    case "$(get 'firewall.@defaults[0].flow_offloading')" in
        ''|0|false|off|no) ;;
        *) fail "disable flow offloading for selective routing" ;;
    esac
    [ -z "$(get network.awg0)" ] || [ "$(get network.awg0.proto)" = amneziawg ] || fail "awg0 collision"
    [ -z "$(get 'network.@amneziawg_awg0[1]')" ] || fail "multiple peers"
    [ "$mode" != existing ] || use_existing
    test -f /etc/iproute2/rt_tables || fail "missing rt_tables"
    awk '!/^#/ && ($1 == 99 || $2 == "vpn") && ($1 != 99 || $2 != "vpn") {exit 1}' /etc/iproute2/rt_tables || fail "table collision"
    ip -4 rule show | awk '/^100:|fwmark 0x1 / && !/^100:.*fwmark 0x1 lookup (vpn|99)$/ {exit 1}' || fail "rule collision"
    # Only migrate the previous installer's fallback. Leave foreign routes alone.
    legacy_route=$(ip -4 route show table 99 2>/dev/null | sed '/^default dev awg0 /d; s/[[:space:]]*$//')
    if [ -n "$legacy_route" ]; then
        [ "$legacy_route" = "prohibit default metric 100" ] || fail "route collision"
        grep -qs 'ip -4 route add prohibit default table 99 metric 100' /usr/sbin/awg-watchdog ||
            fail "unknown fallback route"
        grep -qs '/usr/sbin/awg-watchdog --ensure-guard' /etc/hotplug.d/iface/30-vpnroute ||
            fail "unknown route hook"
    fi
    printf '%s' "$service" | sh -n
    printf '%s' "$hotplug" | sh -n
    printf '%s' "$monitor" | sh -n
}

mark_set() {
    section firewall rule "$1"
    put "$target.src" lan
    put "$target.dest" '*'
    put "$target.proto" all
    put "$target.ipset" "$2"
    put "$target.set_mark" 0x1
    put "$target.target" MARK
    put "$target.family" ipv4
}

configure() {
    step profile
    apply_profile
    step firewall
    section network rule mark0x1
    put "$target.mark" 0x1
    put "$target.priority" 100
    put "$target.lookup" vpn
    section firewall zone awg
    put "$target.network" awg0
    put "$target.input" REJECT
    put "$target.output" ACCEPT
    put "$target.forward" REJECT
    put "$target.masq" 1
    put "$target.mtu_fix" 1
    put "$target.family" ipv4
    section firewall forwarding awg-lan
    put "$target.src" lan
    put "$target.dest" awg
    put "$target.family" ipv4
    section firewall ipset vpn_domains
    put "$target.match" dst_net
    mark_set mark_domains vpn_domains
    section firewall ipset vpn_extra4
    put "$target.match" dst_net
    put "$target.family" ipv4
    put "$target.loadfile" /etc/getdomains/ipv4.lst
    mark_set mark_extra4 vpn_extra4

    step DNS
    [ "$(get stubby.global)" = stubby ] || fail "expected Stubby UCI"
    case "$(get stubby.global.manual)" in
        ''|0|false|off|no) ;;
        *) fail "manual Stubby configuration" ;;
    esac
    put stubby.global.round_robin_upstreams 0
    put stubby.droute_quad9 resolver
    put stubby.droute_quad9.address 9.9.9.10
    put stubby.droute_quad9.tls_auth_name dns10.quad9.net
    dns='dhcp.@dnsmasq[0]'
    put "$dns.confdir" /tmp/dnsmasq.d
    put "$dns.noresolv" 1
    servers=$(get "$dns.server")
    if [ "$servers" != '127.0.0.1#5453 /use-application-dns.net/' ]; then
        # Avoid discarding local split-DNS rules belonging to the administrator.
        [ -z "$servers" ] || [ "$servers" = '127.0.0.1#5453' ] || fail "custom DNS servers"
        note_change dhcp
        if [ "$check" = 0 ]; then
            unset_option "$dns.server"
            uci add_list "$dns.server=127.0.0.1#5453"
            uci add_list "$dns.server=/use-application-dns.net/"
        fi
    fi
}

preflight
packages_installed=0
prepare_packages
if [ "$check" = 0 ]; then
    step snapshot
    mkdir "$work"
    echo "$transaction" > "$work/owner"
    : > "$work/restore"
    cat > "$work/rollback" <<'ROLLBACK_EOF'
# WATCHDOG
ROLLBACK_EOF
    # Ignore SIGHUP, redirect all descriptors and stay independent of SSH.
    ( trap '' HUP; sleep "$timeout"; test -f "$work/rollback" && sh "$work/rollback" "$transaction" ) </dev/null >/dev/null 2>&1 &
    trap 'sh "$work/rollback" "$transaction" >/dev/null 2>&1 || :' EXIT
    if [ "$packages_installed" = 1 ]; then touch "$work/changed"; fi
fi
configure

save_file() {
    if [ -f "$2" ]; then cp -p "$2" "$work/$1.old"; fi
    printf '%s %s\n' "$1" "$2" >> "$work/restore"
}

install_text() {
    if printf '%s\n' "$3" | cmp -s - "$2"; then
        if [ "$4" != 0755 ] || [ -x "$2" ]; then return 0; fi
    fi
    note_change "$1"
    if [ "$check" = 0 ]; then
        save_file "$1" "$2"
        printf '%s\n' "$3" > "$2.awg-new"
        chmod "$4" "$2.awg-new"
        mv "$2.awg-new" "$2"
    fi
}

step files
tables=/etc/iproute2/rt_tables
if ! grep -Eq '^99[[:space:]]+vpn$' "$tables"; then
    note_change tables
    if [ "$check" = 0 ]; then
        save_file tables "$tables"
        printf '\n99 vpn\n' >> "$tables"
    fi
fi
install_text updater /etc/init.d/getdomains "$service" 0755
install_text policy /etc/nftables.d/30-awg-policy.nft "$policy" 0644
install_text monitor /usr/sbin/awg-watchdog "$monitor" 0755
install_text hook /etc/hotplug.d/iface/30-vpnroute "$hotplug" 0644
[ -z "$legacy_route" ] || note_change retire_guard
cron=/etc/crontabs/root
other_jobs=""
if [ -f "$cron" ]; then
    other_jobs=$(awk '
        $1 !~ /^#/ && NF == 6 && $6 == "/usr/sbin/awg-watchdog" { next }
        $1 !~ /^#/ && NF == 7 && $6 == "/etc/init.d/getdomains" && $7 ~ /^(start|warm|repair)$/ { next }
        { print }
    ' "$cron")
fi
# Stagger the five-minute repair job away from downloads and warm-up.
jobs="${other_jobs:+$other_jobs
}$schedule /etc/init.d/getdomains start
7,27,47 * * * * /etc/init.d/getdomains warm
3-58/5 * * * * /etc/init.d/getdomains repair
* * * * * /usr/sbin/awg-watchdog"
install_text cron_changed "$cron" "$jobs" 0600
if [ ! -L /etc/rc.d/S99getdomains ]; then
    note_change enabled
    if [ "$check" = 0 ]; then /etc/init.d/getdomains enable; fi
fi
if [ "$check" = 1 ]; then
    echo "$plan"
    exit 0
fi

step activating
mkdir -p /etc/getdomains
save_file prefixes /etc/getdomains/ipv4.lst
save_file prefix_digest /etc/getdomains/ipv4.sha256
if [ ! -f /etc/getdomains/ipv4.lst ]; then
    touch /etc/getdomains/ipv4.lst
fi
if [ -f "$work/network" ]; then
    ubus call network reload
    n=0
    until ip link show dev awg0 >/dev/null 2>&1 &&
        ip -4 rule show | grep -Eq '^100:.*fwmark 0x1 lookup vpn'; do
        [ "$n" -lt 20 ] || fail "network reload timeout"
        sleep 1
        n=$((n+1))
    done
fi
if [ -f "$work/firewall" ] || [ -f "$work/policy" ]; then
    step checking-firewall
    fw4 check
    /etc/init.d/firewall reload
fi
if ! ip -4 route show table vpn 2>/dev/null | grep -q '^default dev awg0'; then
    note_change added_route
    ip -4 route replace table vpn default dev awg0
fi
if [ -f "$work/cron_changed" ]; then /etc/init.d/cron restart; fi
if [ -f "$work/stubby" ] && /etc/init.d/stubby running; then
    step configuring-stubby
    /etc/init.d/stubby restart
fi
for daemon in cron stubby; do
    if ! "/etc/init.d/$daemon" enabled; then
        note_change "enable_$daemon"
        "/etc/init.d/$daemon" enable
    fi
    if ! "/etc/init.d/$daemon" running; then
        note_change "start_$daemon"
        "/etc/init.d/$daemon" start
    fi
done

step updating-domains
save_file domains /tmp/dnsmasq.d/domains.lst
touch "$work/domains_saved"
if [ -f "$work/dhcp" ]; then /etc/init.d/dnsmasq restart; fi
attempt=0
until nslookup -type=A github.com 127.0.0.1 | grep -Eq '^Address: [0-9]+(\.[0-9]+){3}$'; do
    [ "$attempt" -lt 3 ] || fail "DNS starting"
    attempt=$((attempt+1))
    sleep 1
done
/etc/init.d/getdomains start
if ! cmp -s "$work/domains.old" /tmp/dnsmasq.d/domains.lst; then note_change domains_changed; fi
if ! cmp -s "$work/prefixes.old" /etc/getdomains/ipv4.lst; then note_change prefixes_changed; fi
if ! cmp -s "$work/prefix_digest.old" /etc/getdomains/ipv4.sha256; then note_change prefixes_changed; fi
trap - EXIT
echo PENDING
