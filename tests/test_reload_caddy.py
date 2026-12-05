"""infra/https/reload-caddy.sh, the end of every in-place upgrade's command,
run here with sh in a spare checkout with a stand-in docker, so nothing leaves
this computer.

An in-place upgrade runs it after `docker compose up`, which may have just
started Caddy: its admin endpoint refuses connections for a moment. These
check that a Caddy that isn't ready yet is waited for, within a limit, and
that a configuration Caddy rejects still fails the upgrade.
"""

import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
RELOAD_CADDY = (ROOT / "infra" / "https" / "reload-caddy.sh").read_text()
REFUSED = (
    'Error: sending configuration to instance: performing request: Post "http://'
    'localhost:2019/load": dial tcp 127.0.0.1:2019: connect: connection refused'
)
RESTARTING = (
    "Error response from daemon: Container abc is restarting, wait until the"
    " container is running"
)
INVALID = "Error: adapting config using caddyfile: Caddyfile:3: unrecognized directive"

# Each reload is logged to $CALLS. The first $NOT_READY reloads fail with
# $NOT_READY_ERROR; after that, a reload fails with $RELOAD_ERROR if it's set,
# or succeeds.
FAKE_DOCKER = """#!/bin/sh
echo "docker $*" >>"$CALLS"
case "$*" in
  *"caddy reload"*)
    reloads="$(grep -c 'caddy reload' "$CALLS")"
    if [ "$reloads" -le "${NOT_READY:-0}" ]; then
      echo "$NOT_READY_ERROR" >&2; exit 1
    fi
    if [ -n "${RELOAD_ERROR:-}" ]; then echo "$RELOAD_ERROR" >&2; exit 1; fi ;;
  *"compose logs"*) echo "caddy log line" ;;
esac
"""


@pytest.fixture
def server(tmp_path: Path) -> Path:
    checkout = tmp_path / "groundline"
    checkout.mkdir()
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "docker").write_text(FAKE_DOCKER)
    (bin_dir / "docker").chmod(0o755)
    return checkout


def reload(
    server: Path, **extra: str
) -> tuple[subprocess.CompletedProcess[str], list[str]]:
    """Run the reload as the upgrade's command does, in the server's checkout,
    followed by a line saying the command went on."""
    calls = server.parent / "calls"
    calls.write_text("")
    env = {
        **os.environ,
        "PATH": f"{server.parent / 'bin'}:{os.environ['PATH']}",
        "CALLS": str(calls),
        "GROUNDLINE_RELOAD_ATTEMPTS": "4",
        "GROUNDLINE_RELOAD_WAIT_SECONDS": "0",
        "NOT_READY_ERROR": REFUSED,
        **extra,
    }
    result = subprocess.run(
        ["sh", "-c", f"set -eu\n{RELOAD_CADDY}\necho carried on\n"],
        cwd=server,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    return result, calls.read_text().splitlines()


def reloads(calls: list[str]) -> int:
    return sum("caddy reload" in call for call in calls)


def test_a_running_caddy_reloads_at_once(server: Path):
    result, calls = reload(server)

    assert result.returncode == 0, result.stderr
    assert reloads(calls) == 1
    assert "docker compose exec -T caddy caddy reload" in calls[0]
    assert "Caddy loaded the current configuration" in result.stdout
    assert result.stdout.splitlines()[-1] == "carried on"


@pytest.mark.parametrize("error", [REFUSED, RESTARTING])
def test_a_caddy_that_just_started_is_waited_for(server: Path, error: str):
    result, calls = reload(server, NOT_READY="2", NOT_READY_ERROR=error)

    assert result.returncode == 0, result.stderr
    assert reloads(calls) == 3


def test_a_caddy_that_never_gets_ready_fails_with_its_logs(server: Path):
    result, calls = reload(server, NOT_READY="99")

    assert result.returncode != 0
    assert reloads(calls) == 4
    assert "connection refused" in result.stderr
    assert "Caddy wasn't ready to reload after 4 tries" in result.stderr
    assert "docker compose ps caddy" in calls
    assert any("compose logs" in call for call in calls)
    assert "caddy log line" in result.stderr
    assert "carried on" not in result.stdout


def test_a_configuration_caddy_rejects_fails_without_retrying(server: Path):
    result, calls = reload(server, RELOAD_ERROR=INVALID)

    assert result.returncode != 0
    assert reloads(calls) == 1
    assert "unrecognized directive" in result.stderr
    assert "Caddy refused the configuration" in result.stderr
    assert any("compose logs" in call for call in calls)


def test_a_caddy_that_gets_ready_then_rejects_the_configuration_fails(server: Path):
    result, calls = reload(server, NOT_READY="1", RELOAD_ERROR=INVALID)

    assert result.returncode != 0
    assert reloads(calls) == 2
    assert "Caddy refused the configuration" in result.stderr
