import subprocess
from pathlib import Path


def test_standard_dnsmasq_requires_upgrade(tmp_path):
    script = Path("files/packages.sh").read_text()
    script = script.replace("/etc/init.d/stubby", "/bin/sh")
    sh = (
        """
set -eu
check=1
step() { echo "STEP $*"; }
fail() { step "$*"; exit 1; }
opkg() { exit 3; }
curl() { exit 3; }
dnsmasq() { echo "options: no-nftset no-ipset"; }
"""
        + script
        + "\nprepare_packages\necho READY\n"
    )
    result = subprocess.run(
        ["sh"], input=sh, cwd=tmp_path, text=True, capture_output=True, check=True
    )
    assert "dnsmasq-full" in result.stdout
    assert "READY" not in result.stdout
