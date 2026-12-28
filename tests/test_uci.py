"""Opt-in exercise against an OpenWrt UCI CLI in an isolated tmpfs tree."""

import os
import shlex
import subprocess
from pathlib import Path

import pytest
from test_profile import profile

from action_plugins.openwrt_awg import profile_commands


@pytest.mark.skipif("TEST_OPENWRT" not in os.environ, reason="requires OpenWrt SSH")
def test_new_router_and_repeat(tmp_path):
    source = Path("files/openwrt.sh").read_text().split("\npreflight\n")[0]
    fixture = tmp_path / "synthetic.conf"
    fixture.write_text(profile())
    source = source.replace("# MANAGED_PROFILE", profile_commands("config", fixture))
    script = (
        """
set -eu
umask 077
check=0
sandbox=$(mktemp -d /tmp/uci-test.XXXXXX)
cd "$sandbox"
mkdir config changes state
trap 'rm -f config/* changes/* state/*; rmdir config changes state; cd /; rmdir "$sandbox"' EXIT
uci() { /sbin/uci -c "$sandbox/config" -P "$sandbox/changes" -t "$sandbox/changes" "$@"; }
: > config/network
: > config/firewall
echo 'config dnsmasq' > config/dhcp
echo 'config stubby global' > config/stubby
"""
        + source
        + """
work=$sandbox/state
configure
test "$(uci get network.awg0.awg_h4)" = 103
test "$(uci get network.awg0.addresses)" = 10.77.0.2/32
test "$(uci get 'network.@amneziawg_awg0[0].endpoint_port')" = 51234
test "$(uci get 'firewall.@rule[0].set_mark')" = 0x1
test "$(uci get 'firewall.@rule[1].ipset')" = vpn_extra4
test "$(uci get 'firewall.@rule[1].set_mark')" = 0x1
test "$(uci get 'firewall.@ipset[1].loadfile')" = /etc/getdomains/ipv4.lst
test "$(uci get 'dhcp.@dnsmasq[0].server')" = '127.0.0.1#5453 /use-application-dns.net/'
test "$(uci get stubby.global.round_robin_upstreams)" = 0
test "$(uci get stubby.droute_quad9.tls_auth_name)" = dns10.quad9.net
for c in network firewall dhcp stubby; do test -s "$sandbox/changes/$c"; uci commit "$c"; done
plan=PLAN
configure
test "$plan" = PLAN
"""
    )
    subprocess.run(
        [
            "ssh",
            *shlex.split(os.environ.get("TEST_SSH_OPTIONS", "")),
            os.environ["TEST_OPENWRT"],
            "sh -s",
        ],
        input=script,
        text=True,
        timeout=30,
        check=True,
    )


@pytest.mark.skipif("TEST_OPENWRT" not in os.environ, reason="requires OpenWrt SSH")
def test_check_mode_profile_on_router(tmp_path):
    fixture = tmp_path / "synthetic.conf"
    fixture.write_text(profile())
    target = os.environ["TEST_OPENWRT"].split("@")[-1]
    result = subprocess.run(
        [
            "ansible-playbook",
            "setup.yml",
            "--check",
            "-i",
            target + ",",
            "-u",
            "root",
            "--ssh-common-args=" + os.environ.get("TEST_SSH_OPTIONS", ""),
            "-e",
            "awg_mode=config",
            "-e",
            f"awg_config_file={fixture}",
        ],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, result.stdout
    assert "PLAN network" in result.stdout
    assert "PrivateKey" not in result.stdout
