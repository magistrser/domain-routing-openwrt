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


def test_cron_upgrade_keeps_other_jobs_and_is_idempotent(tmp_path):
    source = Path("files/openwrt.sh").read_text()
    helpers = source[source.index("save_file()") : source.index("\nstep files")]
    cron = source[
        source.index("cron=/etc/crontabs/root") : source.index("if [ ! -L /etc/rc.d/")
    ]
    cron = cron.replace("/etc/crontabs/root", "jobs")
    script = "set -eu\ncheck=0\nwork=.\nschedule='0 */8 * * *'\n" + helpers + cron
    script = "note_change() { echo changed; }\n" + script
    unrelated = "# keep\n1 * * * * echo /etc/init.d/getdomains start\n"
    jobs = tmp_path / "jobs"
    jobs.write_text(unrelated + "1 * * * * /etc/init.d/getdomains start\n" * 2)
    for expected in ("changed\n", ""):
        result = subprocess.run(
            ["sh"],
            input=script,
            cwd=tmp_path,
            check=True,
            text=True,
            capture_output=True,
        )
        assert result.stdout == expected
        assert jobs.read_text() == (
            unrelated
            + "0 */8 * * * /etc/init.d/getdomains start\n"
            + "7,27,47 * * * * /etc/init.d/getdomains warm\n"
            + "3-58/5 * * * * /etc/init.d/getdomains repair\n"
            + "* * * * * /usr/sbin/awg-watchdog\n"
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
