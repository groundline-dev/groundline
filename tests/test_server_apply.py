"""infra/server/apply, run in a spare checkout with stand-in curl (for the
instance metadata service), aws, docker and git, so nothing leaves this computer.

It runs on the server on its first boot and on every upgrade, so these check
what has to hold across runs: the database passwords are made once and kept on
the data volume, and the Anthropic API key is read again each time.
"""

import os
import re
import shutil
import stat
import subprocess
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
APPLY = ROOT / "infra" / "server" / "apply"

FAKES = {
    # IMDSv2: a token, then the metadata paths apply reads.
    "curl": """#!/bin/sh
for arg; do last="$arg"; done
case "$last" in
  */api/token) echo token ;;
  */meta-data/placement/region) echo eu-north-1 ;;
  */meta-data/tags/instance/deployment) echo alice ;;
  */meta-data/tags/instance)
    # TAGS_FAIL: IMDS refuses the read, as with an expired token.
    if [ -n "${TAGS_FAIL:-}" ]; then echo 'curl: (22) 401' >&2; exit 22; fi
    # Tags reach the metadata late: after SWITCH_AFTER reads of the list, it
    # shows SETTING_TAGS_LATER in place of SETTING_TAGS.
    echo read >>"$TAG_READS"
    tags="$SETTING_TAGS"
    reads="$(wc -l <"$TAG_READS")"
    if [ -n "${SWITCH_AFTER:-}" ] && [ "$reads" -gt "$SWITCH_AFTER" ]; then
      tags="$SETTING_TAGS_LATER"
    fi
    printf 'Name\ndeployment\n%s' "$tags" ;;
  */groundline-setting-GROUNDLINE_EVALUATION_TIMEOUT_SECONDS) echo 180.5 ;;
  */groundline-setting-GROUNDLINE_MAX_BODY_BYTES) echo 1048576 ;;
  */groundline-setting-GROUNDLINE_MODEL_MAX_ATTEMPTS) echo '5; rm' ;;
  *) echo "fake curl: unexpected $last" >&2; exit 22 ;;
esac
""",
    "aws": """#!/bin/sh
echo "aws $*" >>"$CALLS"
case "$FAKE_PARAMETER" in
  missing) echo 'An error occurred (ParameterNotFound)' >&2; exit 254 ;;
  denied) echo 'An error occurred (AccessDeniedException)' >&2; exit 254 ;;
  *) echo "$FAKE_PARAMETER" ;;
esac
""",
    "docker": '#!/bin/sh\necho "docker $*" >>"$CALLS"\n',
    # The data volume counts as mounted only when MOUNTED is set.
    "mountpoint": '#!/bin/sh\n[ -n "${MOUNTED:-}" ]\n',
    "xfs_growfs": '#!/bin/sh\necho "xfs_growfs $*" >>"$CALLS"\n',
    "git": "#!/bin/sh\necho aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa\n",
    # With HOLD_UNTIL set, it leaves $HOLD_UNTIL.waiting and pauses until
    # $HOLD_UNTIL exists: apply has written its new .env but not moved it yet.
    "chmod": """#!/bin/sh
if [ -n "${HOLD_UNTIL:-}" ]; then
  touch "$HOLD_UNTIL.waiting"
  while [ ! -e "$HOLD_UNTIL" ]; do sleep 0.05; done
fi
exec /bin/chmod "$@"
""",
}


@pytest.fixture
def server(tmp_path: Path) -> Path:
    """A checkout with infra/server/apply and a stand-in refresh-address."""
    checkout = tmp_path / "opt" / "groundline"
    (checkout / "infra" / "server").mkdir(parents=True)
    shutil.copy2(APPLY, checkout / "infra" / "server" / "apply")
    refresh = checkout / "infra" / "https" / "refresh-address"
    refresh.parent.mkdir(parents=True)
    refresh.write_text('#!/bin/sh\necho refresh-address >>"$CALLS"\n')
    refresh.chmod(0o755)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name, source in FAKES.items():
        (bin_dir / name).write_text(source)
        (bin_dir / name).chmod(0o755)
    return checkout


def apply(
    server: Path,
    parameter: str = "sk-ant-test",
    setting_tags: str = "",
    **extra: str,
) -> subprocess.CompletedProcess[str]:
    """Run apply; EXTRA sets more environment, such as the expected settings."""
    return subprocess.run(
        [str(server / "infra" / "server" / "apply")],
        env=apply_env(server, parameter, setting_tags, **extra),
        capture_output=True,
        text=True,
        timeout=30,
    )


def apply_env(
    server: Path, parameter: str = "sk-ant-test", setting_tags: str = "", **extra: str
) -> dict[str, str]:
    """The environment apply runs in, with the stand-in tools first on PATH."""
    tmp_path = server.parents[1]
    reads = tmp_path / "tag-reads"
    reads.write_text("")
    env = dict(
        os.environ,
        PATH=f"{tmp_path / 'bin'}:{os.environ['PATH']}",
        CALLS=str(tmp_path / "calls"),
        FAKE_PARAMETER=parameter,
        SETTING_TAGS=setting_tags,
        TAG_READS=str(reads),
        GROUNDLINE_DATA_DIR=str(tmp_path / "srv" / "groundline-data"),
        GROUNDLINE_SETTINGS_WAIT_SECONDS="0",
        **extra,
    )
    # Without it, apply reads the tags once, as on a first boot.
    if "GROUNDLINE_EXPECTED_SETTINGS" not in extra:
        env.pop("GROUNDLINE_EXPECTED_SETTINGS", None)
    return env


def secrets(server: Path) -> Path:
    return server.parents[1] / "srv" / "groundline-data" / "secrets" / "db.env"


def env_lines(server: Path) -> list[str]:
    return (server / ".env").read_text().splitlines()


def test_the_first_run_makes_passwords_on_the_data_volume_and_starts_the_stack(
    server: Path,
):
    result = apply(server)

    assert result.returncode == 0, result.stderr
    saved = secrets(server).read_text().splitlines()
    assert [line.split("=")[0] for line in saved] == [
        "POSTGRES_PASSWORD",
        "GROUNDLINE_DB_PASSWORD",
    ]
    for line in saved:
        assert len(line.split("=")[1]) == 48 and int(line.split("=")[1], 16) >= 0
    assert env_lines(server) == [
        *saved,
        "COMPOSE_FILE=compose.yaml:compose.https.yaml",
        "ANTHROPIC_API_KEY=sk-ant-test",
    ]
    for path in (secrets(server), server / ".env"):
        assert stat.S_IMODE(path.stat().st_mode) == 0o600, path
    calls = (server.parents[1] / "calls").read_text().splitlines()
    assert "refresh-address" in calls
    assert any("compose up --detach --build" in call for call in calls)
    assert calls.index("refresh-address") < next(
        i for i, call in enumerate(calls) if "compose up" in call
    )
    parameter = "--name /groundline/alice/anthropic-api-key"
    assert any(
        "ssm get-parameter --region eu-north-1" in call
        and parameter in call
        and "--with-decryption" in call
        for call in calls
    )
    assert "running aaaaaaa" in result.stdout


def test_later_runs_keep_the_passwords_and_read_the_key_again(server: Path):
    assert apply(server, "sk-ant-old").returncode == 0
    first = secrets(server).read_text()

    result = apply(server, "sk-ant-new")

    assert result.returncode == 0, result.stderr
    assert secrets(server).read_text() == first
    assert "ANTHROPIC_API_KEY=sk-ant-new" in env_lines(server)
    assert "made the database passwords" not in result.stdout


def test_a_missing_key_starts_the_app_without_one(server: Path):
    result = apply(server, "missing")

    assert result.returncode == 0, result.stderr
    assert not any(line.startswith("ANTHROPIC_API_KEY") for line in env_lines(server))
    assert "doesn't exist" in result.stdout


def test_any_other_parameter_error_stops_before_changing_env(server: Path):
    assert apply(server, "sk-ant-old").returncode == 0
    before = (server / ".env").read_text()

    result = apply(server, "denied")

    assert result.returncode != 0
    assert "AccessDeniedException" in result.stderr
    assert (server / ".env").read_text() == before
    assert not list(server.glob(".env.*"))


def test_two_runs_at_once_keep_their_own_new_env(server: Path):
    # One writes its new .env, the other writes and moves its own, then the
    # first moves its own: neither moves or removes the other's.
    assert apply(server).returncode == 0
    hold = server.parents[1] / "second-run-done"
    first = subprocess.Popen(
        [str(server / "infra" / "server" / "apply")],
        env=apply_env(server, "sk-ant-first", HOLD_UNTIL=str(hold)),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        waiting = Path(f"{hold}.waiting")
        for _ in range(200):
            if waiting.exists():
                break
            time.sleep(0.05)
        assert waiting.exists(), "the first run didn't write its new .env"

        second = apply(server, "sk-ant-second")
        hold.touch()
        _, errors = first.communicate(timeout=30)
    finally:
        first.kill()

    assert second.returncode == 0, second.stderr
    assert first.returncode == 0, errors
    assert "ANTHROPIC_API_KEY=sk-ant-first" in env_lines(server)
    assert not list(server.glob(".env.*"))


def test_setting_tags_become_env_lines_and_untagged_settings_use_defaults(
    server: Path,
):
    tags = (
        "groundline-setting-GROUNDLINE_EVALUATION_TIMEOUT_SECONDS\n"
        "groundline-setting-GROUNDLINE_MAX_BODY_BYTES\n"
        "groundline-access-mode\n"
    )

    result = apply(server, setting_tags=tags)

    assert result.returncode == 0, result.stderr
    lines = env_lines(server)
    assert lines[-2:] == [
        "GROUNDLINE_EVALUATION_TIMEOUT_SECONDS=180.5",
        "GROUNDLINE_MAX_BODY_BYTES=1048576",
    ]
    assert not any(line.startswith("GROUNDLINE_MODEL") for line in lines)

    # Removing a tag removes the setting, so the app goes back to its default.
    assert apply(server).returncode == 0
    assert not any(
        line.startswith(("GROUNDLINE_EVALUATION", "GROUNDLINE_MAX"))
        for line in env_lines(server)
    )


def test_a_setting_tag_that_isnt_a_number_stops_before_changing_env(server: Path):
    assert apply(server).returncode == 0
    before = (server / ".env").read_text()

    result = apply(
        server, setting_tags="groundline-setting-GROUNDLINE_MODEL_MAX_ATTEMPTS\n"
    )

    assert result.returncode != 0
    assert "isn't a number" in result.stderr
    assert (server / ".env").read_text() == before


TIMEOUT = "groundline-setting-GROUNDLINE_EVALUATION_TIMEOUT_SECONDS\n"
BODY = "groundline-setting-GROUNDLINE_MAX_BODY_BYTES\n"


def test_an_upgrade_waits_for_the_settings_terraform_tagged(server: Path):
    # The tags still show the old settings for the first two reads.
    result = apply(
        server,
        setting_tags="",
        SETTING_TAGS_LATER=TIMEOUT + BODY,
        SWITCH_AFTER="2",
        GROUNDLINE_EXPECTED_SETTINGS=(
            "GROUNDLINE_EVALUATION_TIMEOUT_SECONDS=180.5 "
            "GROUNDLINE_MAX_BODY_BYTES=1048576"
        ),
    )

    assert result.returncode == 0, result.stderr
    assert env_lines(server)[-2:] == [
        "GROUNDLINE_EVALUATION_TIMEOUT_SECONDS=180.5",
        "GROUNDLINE_MAX_BODY_BYTES=1048576",
    ]


def test_an_upgrade_waits_for_a_removed_setting_to_go(server: Path):
    result = apply(
        server,
        setting_tags=TIMEOUT + BODY,
        SETTING_TAGS_LATER=TIMEOUT,
        SWITCH_AFTER="1",
        GROUNDLINE_EXPECTED_SETTINGS="GROUNDLINE_EVALUATION_TIMEOUT_SECONDS=180.5",
    )

    assert result.returncode == 0, result.stderr
    lines = env_lines(server)
    assert "GROUNDLINE_EVALUATION_TIMEOUT_SECONDS=180.5" in lines
    assert not any(line.startswith("GROUNDLINE_MAX_BODY") for line in lines)


def test_an_upgrade_with_no_settings_waits_for_none(server: Path):
    result = apply(
        server,
        setting_tags=BODY,
        SETTING_TAGS_LATER="",
        SWITCH_AFTER="1",
        GROUNDLINE_EXPECTED_SETTINGS="",
    )

    assert result.returncode == 0, result.stderr
    assert not any(line.startswith("GROUNDLINE_MAX") for line in env_lines(server))


def test_settings_that_never_arrive_stop_before_changing_env(server: Path):
    assert apply(server).returncode == 0
    before = (server / ".env").read_text()

    result = apply(
        server,
        setting_tags="",
        GROUNDLINE_EXPECTED_SETTINGS="GROUNDLINE_MAX_BODY_BYTES=1048576",
        GROUNDLINE_SETTINGS_ATTEMPTS="2",
    )

    assert result.returncode != 0
    assert 'show "", not "GROUNDLINE_MAX_BODY_BYTES=1048576"' in result.stderr
    assert (server / ".env").read_text() == before


def test_the_first_boot_reads_the_tags_once(server: Path):
    result = apply(server, setting_tags=BODY, SETTING_TAGS_LATER="", SWITCH_AFTER="1")

    assert result.returncode == 0, result.stderr
    assert "GROUNDLINE_MAX_BODY_BYTES=1048576" in env_lines(server)
    tag_reads = server.parents[1] / "tag-reads"
    assert tag_reads.read_text().count("read") == 1


def test_a_mounted_data_volume_has_its_filesystem_grown(server: Path):
    result = apply(server, MOUNTED="yes")

    assert result.returncode == 0, result.stderr
    calls = (server.parents[1] / "calls").read_text()
    data = server.parents[1] / "srv" / "groundline-data"
    assert f"xfs_growfs {data}" in calls
    # Before the stack starts on it.
    assert calls.index("xfs_growfs") < calls.index("docker compose up")


def test_nothing_is_grown_without_a_mounted_data_volume(server: Path):
    result = apply(server)

    assert result.returncode == 0, result.stderr
    assert "xfs_growfs" not in (server.parents[1] / "calls").read_text()


@pytest.mark.parametrize("expected", [None, "GROUNDLINE_MAX_BODY_BYTES=1048576"])
def test_a_failed_tag_read_stops_before_env_is_rewritten(
    server: Path, expected: str | None
):
    # A first boot reads the tags once; an upgrade waits for the expected ones.
    assert apply(server).returncode == 0
    before = (server / ".env").read_text()
    extra = {"GROUNDLINE_EXPECTED_SETTINGS": expected} if expected else {}

    result = apply(server, parameter="sk-ant-new", TAGS_FAIL="1", **extra)

    assert result.returncode != 0
    assert "couldn't read the server's tags" in result.stderr
    assert (server / ".env").read_text() == before


@pytest.mark.parametrize(
    ("script", "attempts", "wait"),
    [
        (
            "infra/server/apply",
            "GROUNDLINE_SETTINGS_ATTEMPTS",
            "GROUNDLINE_SETTINGS_WAIT_SECONDS",
        ),
        ("infra/https/refresh-address", "GROUNDLINE_ADDRESS_ATTEMPTS", None),
    ],
)
def test_the_metadata_token_outlasts_the_longest_wait(
    script: str, attempts: str, wait: str | None
):
    # A token that expired mid-wait would turn every later read into a 401.
    source = (ROOT / script).read_text()
    [ttl] = re.findall(r"metadata-token-ttl-seconds: (\d+)", source)
    [tries] = re.findall(r"\$\{" + attempts + r":-(\d+)\}", source)
    if wait:
        [seconds] = re.findall(r"\$\{" + wait + r":-(\d+)\}", source)
    else:
        [seconds] = re.findall(r"^\s*sleep (\d+)$", source, re.M)
    assert int(ttl) > int(tries) * (int(seconds) + 10)
