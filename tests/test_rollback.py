import subprocess
from pathlib import Path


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
