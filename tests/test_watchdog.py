"""Exercise the actual monitoring loop with a private clock and fake network."""

import os
import subprocess
from pathlib import Path


def test_recovery_is_scoped_and_rate_limited(tmp_path):
    source = Path("files/awg-watchdog.sh").read_text()
    script = tmp_path / "monitor"
    script.write_text(
        source.replace("/tmp/", f"{tmp_path}/")
        .replace("/proc/uptime", "uptime")
        .replace("/etc/init.d/getdomains", "getdomains")
    )
    for name, body in {
        "logger": 'echo "$*" >> events',
        "flock": "exit 0",
        "ubus": 'echo "$*" >> actions',
        "getdomains": 'echo "$1" >> prefix_checks; test "$1" = check && test ! -f lost',
        "ping": 'test -f connected && echo "$*" | grep -q -- "-I awg0"',
        "curl": "exit 1",
        "ip": """case "$*" in
        "-4 route show default") test -f offline || echo 'default dev wan';;
        "-4 rule show") echo '100: from all fwmark 0x1 lookup vpn';;
        "-4 route show table vpn") echo 'default dev awg0 scope link';;
        *) exit 1;;
        esac""",
        "nft": """case "$*" in
        *mangle_prerouting) echo '@vpn_domains meta mark set 0x00000001'
            echo '@vpn_extra4 meta mark set 0x00000001';;
        *awg_guard) test -f detached || echo 'type filter hook forward priority filter - 10; policy accept;'
            test -f broken || echo 'oifname != "awg0" ip daddr @vpn_domains counter drop
            oifname != "awg0" ip daddr @vpn_extra4 counter drop
            oifname != "awg0" meta nfproto ipv4 meta mark 0x00000001 counter drop';;
        esac""",
        # A handshake may finish across a second boundary while awg is running.
        "date": "if test -f sampled; then echo 5001; else echo 5000; fi",
        "awg": """touch sampled
            if test -f stale; then echo "peer 1"; else echo "peer 5001"; fi""",
    }.items():
        tool = tmp_path / name
        tool.write_text("#!/bin/sh\n" + body + "\n")
        tool.chmod(0o755)
    env = dict(os.environ, PATH=str(tmp_path) + ":" + os.environ["PATH"])

    def run(now, *args):
        (tmp_path / "sampled").unlink(missing_ok=True)
        (tmp_path / "uptime").write_text(f"{now}.50 0\n")
        return subprocess.run(
            ["sh", script, *args], env=env, cwd=tmp_path, timeout=5, check=False
        ).returncode

    actions = tmp_path / "actions"
    for _ in range(3):
        assert run(5000, "--check") != 0
    run(5000)
    run(5060)
    connected = tmp_path / "connected"
    connected.touch()
    assert run(5120, "--check") == 0
    assert run(5120) == 0
    (tmp_path / "lost").touch()
    assert run(5140, "--check") != 0
    assert (tmp_path / "lost").exists()
    assert run(5150) == 0
    assert (tmp_path / "prefix_checks").read_text().splitlines() == ["check", "check"]
    (tmp_path / "lost").unlink()
    for fault in ("broken", "detached", "stale", "offline", "openwrt-awg-apply"):
        flag = tmp_path / fault
        flag.touch()
        if fault in ("broken", "detached", "stale"):
            assert run(5180, "--check") != 0
        if fault == "offline":
            connected.unlink()
            for now in (5180, 5240, 5300):
                run(now)
        if fault == "openwrt-awg-apply":
            run(5360)
        flag.unlink()
    run(5420)
    run(5480)
    assert not actions.exists()
    run(5540)
    cycle = ["call network.interface.awg0 down", "call network.interface.awg0 up"]
    assert actions.read_text().splitlines() == cycle
    for now in range(5600, 6140, 60):
        run(now)
    assert actions.read_text().splitlines() == cycle
    run(6140)
    assert actions.read_text().splitlines() == cycle * 2
