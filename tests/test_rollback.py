import subprocess
from pathlib import Path

import pytest


@pytest.mark.parametrize("failure", ["firewall", "commit", "none"])
def test_retire_route_after_checks_with_rollback(tmp_path, failure):
    work = tmp_path / "pending"
    work.mkdir()
    (work / "owner").write_text("current")
    for marker in ("restore", "retire_guard", "changed", "stubby", "start_stubby"):
        (work / marker).touch()
    events = tmp_path / "events"
    stubs = f"""
events={events}
failure={failure}
ip() {{
    case "$*" in
        '-4 route show default') echo 'default dev wan';;
        '-4 rule show') echo '100: from all fwmark 0x1 lookup vpn';;
        '-4 route show table vpn') echo 'default dev awg0 scope link';;
        *) echo "$*" >> "$events";;
    esac
}}
nft() {{ echo 'ipv4_addr tcp dport 53 udp dport 53 redirect to :53'; }}
nslookup() {{ echo 'Address: 192.0.2.1'; }}
monitor() {{ echo check >> "$events"; test "$failure" != firewall; }}
uci() {{ test "$failure" != commit; }}
sleep() {{ :; }}
logger() {{ :; }}
"""

    def script(name):
        body = Path(f"files/{name}.sh").read_text()
        for path in (
            "/etc/init.d/cron",
            "/etc/init.d/dnsmasq",
            "/etc/init.d/stubby",
            '"/etc/init.d/$daemon"',
        ):
            body = body.replace(path, "true")
        return stubs + body.replace("/tmp/openwrt-awg-apply", str(work)).replace(
            "/usr/sbin/awg-watchdog", "monitor"
        )

    (work / "rollback").write_text(script("rollback"))
    result = subprocess.run(
        ["sh", "-s"],
        input="set -eu\ntransaction=current\n" + script("confirm"),
        text=True,
        timeout=5,
        check=False,
    )
    assert (result.returncode == 0) == (failure == "none")
    calls = events.read_text().splitlines()
    assert calls[0] == "check"
    routes = [line for line in calls if line != "check"]
    removed = "-4 route del prohibit default table 99 metric 100"
    restored = "-4 route add prohibit default table 99 metric 100"
    assert (
        routes
        == {"firewall": [], "commit": [removed, restored], "none": [removed]}[failure]
    )


def test_disconnected_session_restores_its_own_files(tmp_path):
    pending = tmp_path / "pending"
    pending.mkdir()
    (pending / "owner").write_text("current")
    dest = tmp_path / "service"
    dest.write_text("invalid")
    (pending / "updater.old").write_text("working")
    (pending / "restore").write_text(f"updater {dest}\n")
    script = Path("files/rollback.sh").read_text()
    script = script.replace("/tmp/openwrt-awg-apply", str(pending)).replace(
        "logger -t", "echo"
    )
    for owner in ["previous", "current"]:
        subprocess.run(
            ["sh", "-s", owner], input=script, text=True, check=True, timeout=5
        )
        assert dest.read_text() == ("working" if owner == "current" else "invalid")


def test_watchdog_survives_closed_ssh(tmp_path):
    import time

    source = Path("files/openwrt.sh").read_text()
    guard = source[source.index("    # Ignore SIGHUP") : source.index("    trap 'sh")]
    guard = "timeout=1\n" + guard
    rollback = Path("files/rollback.sh").read_text()
    work = tmp_path / "pending"
    work.mkdir()
    target = tmp_path / "target"
    target.write_text("changed")
    (work / "hook.old").write_text("original")
    (work / "restore").write_text(f"hook {target}\n")
    (work / "owner").write_text("test")
    (work / "rollback").write_text(
        rollback.replace("/tmp/openwrt-awg-apply", str(work)).replace(
            "logger -t", "echo"
        )
    )
    subprocess.run(
        ["sh"],
        input=f'work="{work}"\ntransaction=test\n' + guard,
        text=True,
        check=True,
    )
    for _ in range(40):
        if target.read_text() == "original":
            break
        time.sleep(0.1)
    assert target.read_text() == "original"
