import os
import shlex
import subprocess

from jinja2 import Environment, FileSystemLoader, StrictUndefined


def render(subnets=()):
    env = Environment(loader=FileSystemLoader("templates"), undefined=StrictUndefined)
    env.filters["quote"] = shlex.quote
    return env.get_template("openwrt-getdomains.j2").render(
        tunnel="awg",
        country="russia-inside",
        ansible_distribution_major_version="23",
        additional_domain_lists=["https://example.org/custom.txt"],
        additional_subnet_lists=subnets,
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
            *'--interface if!awg0'*nets.txt*) cat nets;;
            *custom.txt*) cat custom;;
            *) cat primary;;
            esac""",
        "flock": "exit 0",
        "sha256sum": "shasum -a 256",
        "nft": 'test ! -f reject || exit 1; if [ "$1" = -f ]; then cp "$2" applied; fi',
        "logger": "exit 0",
        "dnsmasq": "test ! -e invalid",
        "restart": "echo restart >> restarts",
    }.items():
        tool = tmp_path / cmd
        tool.write_text("#!/bin/sh\n" + body + "\n")
        tool.chmod(0o755)
    environment = dict(os.environ, PATH=str(tmp_path) + ":" + os.environ["PATH"])

    def update():
        return subprocess.run(
            ["sh", service], cwd=tmp_path, env=environment, timeout=5, check=False
        )

    # Run the same service with isolated state and a fake DNS daemon.
    def install(script):
        service.write_text(
            (script + "\nstart\n")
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
