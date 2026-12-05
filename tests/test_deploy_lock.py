"""infra/server/deploy-lock.sh, the start of every in-place upgrade's command,
run here with sh and a stand-in flock (macOS has none) that takes the same
kernel lock, so nothing leaves this computer.

Two deploys mustn't change one server's checkout, .env and services at once:
a retry can start while the upgrade an interrupted deploy stopped watching is
still running, and a redeploy can reach a new server while it's still starting.
These check that an upgrade waits its turn, within limits, and that one that
can't get it changes nothing.
"""

import fcntl
import os
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
DEPLOY_LOCK = (ROOT / "infra" / "server" / "deploy-lock.sh").read_text()

# flock [--nonblock | --wait SECONDS] FD, as util-linux's flock takes it.
FAKE_FLOCK = f"""#!{sys.executable}
import fcntl, sys, time
args = sys.argv[1:]
fd = int(args[-1])
wait = 0.0 if "--nonblock" in args else None
if "--wait" in args:
    wait = float(args[args.index("--wait") + 1])
until = time.monotonic() + (wait or 0)
while True:
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        sys.exit(0)
    except BlockingIOError:
        if wait is not None and time.monotonic() >= until:
            sys.exit(1)
        time.sleep(0.05)
"""


@pytest.fixture
def server(tmp_path: Path) -> Path:
    """A server whose first start is done, with the stand-in flock and a
    stand-in cloud-init whose status is the cloud-init-status file."""
    (tmp_path / "markers").mkdir()
    (tmp_path / "markers" / "bootstrap-done").touch()
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin" / "flock").write_text(FAKE_FLOCK)
    (tmp_path / "bin" / "flock").chmod(0o755)
    (tmp_path / "bin" / "cloud-init").write_text(
        f"#!/bin/sh\ncat '{tmp_path / 'cloud-init-status'}'\n"
    )
    (tmp_path / "bin" / "cloud-init").chmod(0o755)
    (tmp_path / "cloud-init-status").write_text("status: done\n")
    return tmp_path


def starting(server: Path):
    """The server's first start is still running."""
    (server / "markers" / "bootstrap-done").unlink()
    (server / "cloud-init-status").write_text("status: running\n")


def upgrade(server: Path, then: str = "", **extra: str) -> subprocess.Popen[str]:
    """Start the lock, then THEN and a line saying the upgrade ran, as the
    upgrade's command does."""
    env = {
        **os.environ,
        "PATH": f"{server / 'bin'}:{os.environ['PATH']}",
        "GROUNDLINE_MARKER_DIR": str(server / "markers"),
        "GROUNDLINE_DEPLOY_LOCK": str(server / "deploy-lock"),
        "GROUNDLINE_LOCK_POLL_SECONDS": "0.05",
        **extra,
    }
    script = f"set -eu\n{DEPLOY_LOCK}\n{then}\necho upgrading\n"
    return subprocess.Popen(
        ["sh", "-c", script],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )


def finish(run: subprocess.Popen[str]) -> tuple[int, str, str]:
    out, err = run.communicate(timeout=30)
    return run.returncode, out, err


@pytest.fixture
def held(server: Path) -> Iterator[int]:
    """The deploy lock, held by an earlier upgrade that started at 10:00."""
    lock = server / "deploy-lock"
    lock.write_text("started at 2026-12-02T10:00:00Z\n")
    fd = os.open(lock, os.O_WRONLY | os.O_APPEND)
    fcntl.flock(fd, fcntl.LOCK_EX)
    yield fd
    os.close(fd)


def eventually(path: Path) -> bool:
    for _ in range(200):
        if path.exists():
            return True
        time.sleep(0.05)
    return False


def test_an_upgrade_with_the_server_to_itself_goes_ahead(server: Path):
    status, out, err = finish(upgrade(server))

    assert status == 0, err
    assert out.splitlines() == ["upgrading"]
    assert (server / "deploy-lock").read_text().startswith("started at ")


def test_upgrades_one_after_another_each_go_ahead(server: Path):
    for _ in range(2):
        status, out, err = finish(upgrade(server))
        assert status == 0, err
        assert "upgrading" in out


def test_a_second_upgrade_waits_for_the_first_to_finish(server: Path):
    # The first stands in for an upgrade a deploy stopped watching.
    release = server / "release"
    first = upgrade(
        server,
        then=f"touch '{server}/first-in'\n"
        f"while [ ! -e '{release}' ]; do sleep 0.05; done\n"
        f"touch '{server}/first-done'",
    )
    assert eventually(server / "first-in")

    second = upgrade(server, then=f"[ -e '{server}/first-done' ]")
    time.sleep(0.5)
    assert second.poll() is None, "the second upgrade didn't wait"
    release.touch()

    assert finish(first)[0] == 0
    status, out, err = finish(second)
    assert status == 0, err
    assert "another deploy is changing the server (started at " in out
    assert out.splitlines()[-1] == "upgrading"


def test_an_upgrade_goes_ahead_once_the_earlier_one_lets_go(server: Path, held: int):
    threading.Timer(0.3, fcntl.flock, [held, fcntl.LOCK_UN]).start()

    status, out, err = finish(upgrade(server, GROUNDLINE_LOCK_WAIT_SECONDS="10"))

    assert status == 0, err
    assert (
        "another deploy is changing the server (started at 2026-12-02T10:00:00Z); "
        "waiting up to 10 minutes" in out
    )
    assert "upgrading" in out


def test_an_upgrade_that_cant_get_the_lock_changes_nothing(server: Path, held: int):
    status, out, err = finish(upgrade(server, GROUNDLINE_LOCK_WAIT_SECONDS="0.3"))

    assert status != 0
    assert (
        "another deploy is still changing the server "
        "(started at 2026-12-02T10:00:00Z), so this one changed nothing" in err
    )
    assert "upgrading" not in out


def test_an_upgrade_waits_for_the_servers_first_start(server: Path):
    starting(server)
    threading.Timer(0.3, (server / "markers" / "bootstrap-done").touch).start()

    status, out, err = finish(upgrade(server, GROUNDLINE_BOOTSTRAP_WAIT_SECONDS="10"))

    assert status == 0, err
    assert out.splitlines() == ["upgrading"]


def test_a_server_still_starting_after_the_limit_isnt_upgraded(server: Path):
    starting(server)

    status, out, err = finish(upgrade(server, GROUNDLINE_BOOTSTRAP_WAIT_SECONDS="0"))

    assert status != 0
    assert "the server is still starting for the first time" in err
    assert "upgrading" not in out
    assert not (server / "deploy-lock").exists()


def test_a_server_whose_first_start_failed_is_upgraded_anyway(server: Path):
    # A new commit can fix what stopped it, and nothing else is running.
    (server / "markers" / "bootstrap-done").unlink()
    (server / "markers" / "bootstrap-failed").touch()

    status, out, err = finish(upgrade(server))

    assert status == 0, err
    assert "first start failed" in out
    assert "upgrading" in out


def test_a_first_start_cut_off_without_a_marker_is_upgraded_anyway(server: Path):
    # Such as by a reboot: cloud-init has finished, and no marker says how
    # bootstrap went, so waiting longer wouldn't bring one.
    (server / "markers" / "bootstrap-done").unlink()

    status, out, err = finish(upgrade(server))

    assert status == 0, err
    assert "first start ended without finishing" in out
    assert "upgrading" in out


def test_an_upgrade_stops_waiting_once_the_first_start_ends(server: Path):
    starting(server)
    threading.Timer(
        0.3, (server / "cloud-init-status").write_text, ["status: done\n"]
    ).start()

    started = time.monotonic()
    status, out, err = finish(upgrade(server, GROUNDLINE_BOOTSTRAP_WAIT_SECONDS="20"))

    assert status == 0, err
    assert time.monotonic() - started < 10
    assert "first start ended without finishing" in out
    assert out.splitlines()[-1] == "upgrading"
