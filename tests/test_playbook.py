import subprocess
from pathlib import Path

import yaml


def test_ansible_tasks():
    for path in Path("tasks").glob("*.yml"):
        assert isinstance(yaml.safe_load(path.read_text()), list)
    subprocess.run(
        ["ansible-playbook", "setup.yml", "-i", "testhost,", "--syntax-check"],
        check=True,
    )


def test_legacy_templates_keep_wireguard_and_openvpn():
    from jinja2 import Environment, FileSystemLoader, StrictUndefined

    env = Environment(loader=FileSystemLoader("templates"), undefined=StrictUndefined)
    for tunnel, interface in (("wg", "wg0"), ("openvpn", "tun0"), ("singbox", "tun0")):
        route = env.get_template("openwrt-30-vpnroute.j2").render(tunnel=tunnel)
        assert f"default dev {interface}" in route
        updater = env.get_template("openwrt-getdomains.j2").render(
            tunnel=tunnel,
            country="russia-inside",
            ansible_distribution_major_version="23",
            list_subnet=False,
            list_ip=False,
            list_community=False,
        )
        assert "Russia/inside-dnsmasq-nfset.lst" in updater
        assert "fetch_list" not in updater
