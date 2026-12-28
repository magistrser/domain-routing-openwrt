# AWG kernel packages must already match the running kernel. Use the
# router's own signed feeds for userspace DNS dependencies, never third-party IPKs.
has_nftset() {
    dnsmasq --version 2>/dev/null | grep -Eq '(^|[[:space:]])nftset([[:space:]]|$)'
}

prepare_packages() {
    missing=''
    command -v curl >/dev/null || missing="$missing curl"
    test -x /etc/init.d/stubby || missing="$missing stubby"
    has_nftset || missing="$missing dnsmasq-full"
    [ -n "$missing" ] || return 0
    command -v opkg >/dev/null || fail "install prerequisites first:$missing"
    if [ "$check" = 1 ]; then
        echo "PLAN$missing"
        exit 0
    fi
    step "install packages:$missing"
    opkg update >/dev/null
    for package in $missing; do
        if [ "$package" != dnsmasq-full ]; then
            opkg install "$package" >/dev/null
            continue
        fi
        (
            dir=$(mktemp -d /tmp/awg-dns.XXXXXX)
            cd "$dir"
            # Require both IPKs locally before switching the stock resolver.
            opkg list-installed | grep -q '^dnsmasq - ' || fail "unsupported DNS package"
            opkg download dnsmasq dnsmasq-full >/dev/null
            test -s ./dnsmasq_*.ipk && test -s ./dnsmasq-full_*.ipk || exit 1
            mkdir cache
            opkg --cache "$dir/cache" --download-only install ./dnsmasq-full_*.ipk >/dev/null
            opkg remove dnsmasq >/dev/null
            if ! opkg --cache "$dir/cache" install ./dnsmasq-full_*.ipk >/dev/null; then
                opkg install ./dnsmasq_*.ipk >/dev/null && /etc/init.d/dnsmasq restart
                fail "DNS package replacement"
            fi
            has_nftset || fail "missing nftset support"
            rm -f ./*.ipk ./cache/*.ipk
            rmdir cache || :
            cd /
            rmdir "$dir" || :
        )
    done
    packages_installed=1
}
