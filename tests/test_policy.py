"""Opt-in packet test. No host interfaces, network, volumes or VPN required."""

import os
import subprocess
from pathlib import Path

import pytest
from jinja2 import Environment, FileSystemLoader, StrictUndefined

from action_plugins.openwrt_awg import validate


def test_policy_inputs():
    args = {
        "tunnel": "awg",
        "resolver": "stubby",
        "country": "russia-inside",
        "sources": [],
        "subnet_sources": ["https://example.org/cidr.txt"],
        "minimum_primary": 900,
        "minimum_subnets": {"https://example.org/cidr.txt": 9},
        "warm_hosts": ["www.example.org"],
        "domains": [],
        "dns_exempt_ipv4": ["10.77.0.3"],
        "block_dns_853": False,
        "schedule": "0 */8 * * *",
    }
    validate(args)
    for bad in [
        {"dns_exempt_ipv4": ["10.77.0.3 } accept"]},
        {"dns_exempt_ipv4": ["10.0.0.0/8"]},
        {"block_dns_853": "false"},
        {"subnet_sources": ["http://example.org/subnets"]},
        {"warm_hosts": ["bad;host.example"]},
        {"minimum_primary": 0},
        {"minimum_subnets": {"https://example.org/cidr.txt": -1}},
        {"minimum_subnets": {"https://typo.example.org/cidr.txt": 3}},
    ]:
        with pytest.raises((TypeError, ValueError)):
            validate(args | bad)


def render_policy(block=False):
    env = Environment(loader=FileSystemLoader("templates"), undefined=StrictUndefined)
    return env.get_template("awg-policy.nft.j2").render(
        dns_exempt_ipv4=["10.77.0.3"], block_dns_853=block
    )


@pytest.mark.skipif("AWG_TEST_IMAGE" not in os.environ, reason="requires Docker")
def test_guard_survives_tunnel_loss_without_firewall():
    script = """
cat >/tmp/monitor <<'END'
MONITOR
END
ip link add wan type dummy
ip link set wan up
ip route add default dev wan
ip rule add priority 100 fwmark 1 table 99
sh /tmp/monitor --ensure-guard
ip link add awg0 type dummy
ip link set awg0 up
ip route replace table 99 default dev awg0
sh /tmp/monitor --ensure-guard
ip -4 route get 192.0.2.1 mark 1 | grep -q 'dev awg0'
ip link del awg0
if ip -4 route get 192.0.2.1 mark 1; then exit 1; fi
ip -4 route show table 99 | grep -q '^prohibit default metric 100'
ip -4 route get 192.0.2.1 | grep -q 'dev wan'
"""
    subprocess.run(
        [
            "docker",
            "run",
            "--rm",
            "-i",
            "--network",
            "none",
            "--cap-add",
            "NET_ADMIN",
            "--entrypoint",
            "sh",
            os.environ["AWG_TEST_IMAGE"],
            "-eu",
        ],
        input=script.replace("MONITOR", Path("files/awg-watchdog.sh").read_text()),
        text=True,
        check=True,
        timeout=30,
    )


@pytest.mark.skipif("AWG_TEST_IMAGE" not in os.environ, reason="requires Docker")
@pytest.mark.parametrize("block", [False, True])
def test_forwarding_without_tunnel(block):
    script = """
ip link add lan type veth peer name client
ip addr add 10.77.0.1/24 dev lan
ip addr add 10.77.0.2/24 dev client
ip addr add 10.77.0.3/24 dev client
ip link set lan up
ip link set client up
for name in awg0 wan; do
    ip link add "$name" type dummy
    ip link set "$name" up
done
ip route add default dev wan
ip route add table 111 default dev client
for id in 1 2 3 4; do
    ip neigh add "192.0.2.$id" lladdr "$(cat /sys/class/net/lan/address)" dev client
done
ip rule add priority 50 iif lo from 10.77.0.0/24 table 111
ip rule add priority 100 fwmark 1 table 99
ip route add table 99 default dev awg0
nft -f - <<'EOF'
table inet fw4 {
    define lan_devices = { "lan" }
    set vpn_domains { type ipv4_addr; elements = { 192.0.2.1 }; }
    set vpn_extra4 { type ipv4_addr; elements = { 192.0.2.2 }; }
    # Keep the simulated client's connection tracking separate from LAN ingress.
    chain client_ct {
        type filter hook output priority raw;
        oifname "client" ct zone set 23
    }
    chain mangle_prerouting {
        type filter hook prerouting priority mangle;
        ip daddr @vpn_domains meta mark set 1
        ip daddr @vpn_extra4 meta mark set 1
    }
    POLICY
    chain tally {
        type filter hook forward priority 0;
        oifname "wan" ip daddr { 192.0.2.1, 192.0.2.2 } counter
        oifname "wan" ip daddr 192.0.2.3 udp dport 443 counter
        oifname "awg0" counter
        oifname "wan" udp dport 53 counter
        oifname "wan" udp dport 853 counter
    }
}
EOF
python3 - <<'PY'
import re, socket, subprocess, time

def send(src, dst, port):
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.bind(("10.77.0." + str(src), 0))
        sock.sendto(b"probe", ("192.0.2." + str(dst), port))

def check(expected):
    time.sleep(0.1)
    rules = subprocess.check_output("nft list chain inet fw4 tally".split(), text=True)
    counts = list(map(int, re.findall(r"packets (\\d+)", rules)))
    assert counts == expected, rules

for dst in (1, 2, 3):
    send(2, dst, 443)
check([0, 1, 2, 0, 0])
subprocess.run("ip link del awg0".split(), check=True)
for dst in (1, 2, 3):
    send(2, dst, 443)
send(3, 1, 443)
check([0, 2, 2, 0, 0])
# Even if marking disappears, the sets still block selected addresses.
subprocess.run("nft flush chain inet fw4 mangle_prerouting".split(), check=True)
send(2, 2, 443)
with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as resolver:
    resolver.bind(("10.77.0.1", 53))
    resolver.settimeout(1)
    send(2, 4, 53)
    assert resolver.recv(20) == b"probe"
send(3, 4, 53)
send(2, 4, 853)
send(3, 4, 853)
check([0, 2, 2, 1, ENCRYPTED])
PY
"""
    subprocess.run(
        [
            "docker",
            "run",
            "-i",
            "--rm",
            "--network",
            "none",
            "--cap-add",
            "NET_ADMIN",
            "--sysctl",
            "net.ipv4.ip_forward=1",
            "--sysctl",
            "net.ipv4.conf.all.accept_local=1",
            "--sysctl",
            "net.ipv4.conf.all.rp_filter=0",
            "--sysctl",
            "net.ipv4.conf.default.rp_filter=0",
            "--entrypoint",
            "sh",
            os.environ["AWG_TEST_IMAGE"],
            "-eu",
        ],
        input=script.replace("POLICY", render_policy(block)).replace(
            "ENCRYPTED", "1" if block else "2"
        ),
        text=True,
        check=True,
        timeout=30,
    )
