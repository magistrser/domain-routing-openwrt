import os
import shlex
import subprocess

import pytest
from jinja2 import Environment, FileSystemLoader, StrictUndefined


def render(subnets=(), **settings):
    settings.setdefault("dns_warm_hosts", [])
    env = Environment(loader=FileSystemLoader("templates"), undefined=StrictUndefined)
    env.filters["quote"] = shlex.quote
    return env.get_template("openwrt-getdomains.j2").render(
        tunnel="awg",
        country="russia-inside",
        ansible_distribution_major_version="23",
        additional_domain_lists=["https://example.org/custom.txt"],
        additional_subnet_lists=subnets,
        primary_min_domains=2,
        **settings,
        additional_domains=[],
        list_subnet=False,
        list_ip=False,
        list_community=False,
    )


def test_two_sources_cache_and_removal(tmp_path):
    script = render()
    assert "https://example.org/custom.txt" in script
    assert "nft flush" not in script
    service = tmp_path / "getdomains"
    primary = tmp_path / "primary"
    primary.write_text(
        "nftset=/.ua/4#inet#fw4#vpn_domains\nnftset=/youtube.com/4#inet#fw4#vpn_domains\n"
    )
    custom = tmp_path / "custom"
    custom.write_text("# hi\nExample.ORG\r\nexample.org\nyoutube.com\n")
    for cmd, body in {
        "curl": """case "$*" in
            *'--interface if!awg0'*nets.txt*|*'--interface if!awg0'*cidr.txt*) cat nets;;
            *custom.txt*) cat custom;;
            *) cat primary;;
            esac""",
        "flock": "exit 0",
        "sha256sum": "shasum -a 256",
        "nslookup": """echo "$*" >> queries
            test ! -f dns-failure || exit 1
            echo 'Address: 127.0.0.1:53'
            echo 'Address: 203.0.113.8'""",
        "nft": """test ! -f reject || exit 1
            case "$1" in
                get) grep -q '203.0.113.8' learned 2>/dev/null;;
                add) echo "$*" >> learned;;
                -n) echo 'type ipv4_addr'
                    if test -s active; then echo "elements = { $(cat active) }"; fi;;
                -f) cp "$2" applied; awk '/add element/{print $7}' applied > active;;
            esac""",
        "logger": "exit 0",
        "dnsmasq": "test ! -e invalid",
        "restart": "echo restart >> restarts",
    }.items():
        tool = tmp_path / cmd
        tool.write_text("#!/bin/sh\n" + body + "\n")
        tool.chmod(0o755)
    environment = dict(os.environ, PATH=str(tmp_path) + ":" + os.environ["PATH"])

    def update(action="start"):
        return subprocess.run(
            ["sh", service, action],
            cwd=tmp_path,
            env=environment,
            timeout=5,
            check=False,
        )

    # Run the same service with isolated state and a fake DNS daemon.
    def install(script):
        service.write_text(
            (script + '\n"$1"\n')
            .replace("/tmp/", f"{tmp_path}/")
            .replace("/etc/getdomains", str(tmp_path / "cache"))
            .replace("/etc/init.d/dnsmasq", str(tmp_path / "restart"))
        )

    install(script)
    target = tmp_path / "dnsmasq.d/domains.lst"
    assert update().returncode == 0
    assert target.read_text().splitlines() == [
        "nftset=/.ua/4#inet#fw4#vpn_domains",
        "nftset=/example.org/4#inet#fw4#vpn_domains",
        "nftset=/youtube.com/4#inet#fw4#vpn_domains",
    ]
    baseline = target.read_bytes()
    assert update().returncode == 0
    assert (tmp_path / "restarts").read_text().splitlines() == ["restart"]
    primary.write_text("nftset=/youtube.com/4#inet#fw4#vpn_domains\n" * 5)
    assert update().returncode == 0
    assert target.read_bytes() == baseline
    # Adding a direct route should not rewrite or restart DNS.
    custom.write_text("example.org\n149.154.160.0/20\n149.154.160.0/20\n")
    assert update().returncode == 0
    networks = tmp_path / "cache/ipv4.lst"
    assert networks.read_text() == "149.154.160.0/20\n"

    assert (tmp_path / "applied").read_text().splitlines() == [
        "flush set inet fw4 vpn_extra4",
        "add element inet fw4 vpn_extra4 { 149.154.160.0/20 }",
    ]
    assert target.read_bytes() == baseline
    assert (tmp_path / "restarts").read_text().splitlines() == ["restart"]
    for bad in [
        "0.0.0.0/0",
        "127.0.0.0/8",
        "192.168.0.0/16",
        "1.2.3.4/24",
        "1.2.300.0/24",
        "8.8.8.8/32; flush ruleset",
    ]:
        custom.write_text(bad + "\n")
        assert update().returncode == 0
        assert networks.read_text() == "149.154.160.0/20\n"
    custom.write_text("91.108.4.0/22\n")
    (tmp_path / "reject").touch()
    assert update().returncode != 0
    assert networks.read_text() == "149.154.160.0/20\n"
    assert target.read_bytes() == baseline
    (tmp_path / "reject").unlink()
    custom.write_text("server=evil\n")
    primary.unlink()
    target.unlink()
    assert update().returncode == 0
    assert target.read_bytes() == baseline
    custom.write_text("# empty\n")
    (tmp_path / "invalid").touch()
    assert update().returncode != 0
    assert target.read_bytes() == baseline
    (tmp_path / "invalid").unlink()
    assert update().returncode == 0
    assert "example.org" not in target.read_text()
    assert "youtube.com" in target.read_text()
    assert networks.read_text() == ""
    assert (tmp_path / "applied").read_text() == "flush set inet fw4 vpn_extra4\n"

    install(render(["https://example.org/nets.txt"]))
    nets = tmp_path / "nets"
    assert update().returncode != 0  # No cache for this source yet.
    nets.write_text("91.108.4.0/22\n2001:db8::/32\n")
    assert update().returncode == 0
    assert networks.read_text() == "91.108.4.0/22\n"
    for bad in ["", "2001:db8::/32", "foo.org", "1.1.1.0/24\n0.0.0.0/0"]:
        nets.write_text(bad + "\n")
        assert update().returncode == 0
        assert networks.read_text() == "91.108.4.0/22\n"
    nets.write_text("149.154.160.0/20\n")
    assert update().returncode == 0
    assert networks.read_text() == "149.154.160.0/20\n"

    # A custom feed has a floor of one. Reject a large drop, accept exactly 80%.
    five = [f"91.108.{i}.0/24\n" for i in range(5)]
    for size, accepted in [(5, 5), (3, 5), (4, 4)]:
        nets.write_text("".join(five[:size]))
        assert update().returncode == 0
        assert networks.read_text() == "".join(five[:accepted])

    telegram = "https://core.telegram.org/resources/cidr.txt"
    install(render([telegram]))
    nets = tmp_path / "nets"
    complete = "".join(f"91.108.{i}.0/24\n" for i in range(9))
    nets.write_text(complete)
    assert update().returncode == 0
    nets.write_text("91.108.0.0/24\n" * 9)
    assert update().returncode == 0
    assert "91.108.8.0/24" in networks.read_text()
    nets.unlink()
    active = tmp_path / "active"
    active.write_text("91.108.0.0-91.108.8.255")
    (tmp_path / "applied").unlink()
    assert update("check").returncode == 0
    assert update("repair").returncode == 0
    assert not (tmp_path / "applied").exists()
    active.write_text("91.108.0.0-91.108.7.255, 91.108.9.0/24")
    assert update("check").returncode != 0
    assert update("repair").returncode == 0
    assert active.read_text() == complete
    active.write_text("")
    assert update().returncode == 0
    assert active.read_text() == complete
    networks.write_text("91.108.0.0/24\n")
    assert update("repair").returncode != 0
    assert active.read_text() == complete
    assert update().returncode == 0
    assert networks.read_text() == complete
    install(render([telegram], dns_warm_hosts=["www.youtube.com", "notyoutube.com"]))
    assert update("warm").returncode == 0
    assert (tmp_path / "queries").read_text().splitlines() == [
        "-type=A www.youtube.com 127.0.0.1"
    ]
    learned = tmp_path / "learned"
    assert learned.read_text() == "add element inet fw4 vpn_domains { 203.0.113.8 }\n"
    (tmp_path / "dns-failure").touch()
    assert update("warm").returncode != 0
    assert learned.read_text() == "add element inet fw4 vpn_domains { 203.0.113.8 }\n"


@pytest.mark.skipif("AWG_TEST_IMAGE" not in os.environ, reason="requires Docker")
def test_real_prefix_repair_keeps_dns_and_handles_merged_ranges():
    script = (
        render()
        + """
mkdir -p /etc/getdomains
cd /etc/getdomains
printf '%s\\n' 91.108.4.0/22 91.108.8.0/22 91.108.12.0/22 149.154.160.0/20 185.76.151.1/32 >ipv4.lst
sha256sum <ipv4.lst >ipv4.sha256
nft -f - <<'EOF'
table inet fw4 {
    set vpn_extra4 { type ipv4_addr; flags interval; auto-merge; }
    set vpn_domains { type ipv4_addr; elements = { 192.0.2.1 }; }
}
EOF
if check; then exit 1; fi
repair
check
nft get element inet fw4 vpn_extra4 '{ 91.108.15.255 }'
nft get element inet fw4 vpn_extra4 '{ 185.76.151.1 }'
nft delete element inet fw4 vpn_extra4 '{ 149.154.160.0/20 }'
if check; then exit 1; fi
repair
check
nft get element inet fw4 vpn_extra4 '{ 149.154.167.99 }'
nft get element inet fw4 vpn_domains '{ 192.0.2.1 }'
"""
    )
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
        input=script,
        text=True,
        check=True,
        timeout=30,
    )
