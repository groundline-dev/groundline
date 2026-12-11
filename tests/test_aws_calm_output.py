"""Terraform's output goes to the run's log, and each apply is one named step.

The screen shows "Deleting the server and what it uses..." and, when it's done,
"ok: deleted the server and what it uses (6 resources, 2s)"; everything
Terraform printed is in infra/runs/, readable only by you. A failed apply shows
the end of the log and where the rest is. The first Ctrl-C lets Terraform
stop once the calls it has made return, and says so; a second stops it at once.
"""

import json
import os
import re
import signal
import stat
import subprocess
import time
from pathlib import Path
from typing import Any

import pytest

from tests import aws_fakes
from tests.test_aws_access_modes import checkout, invocation_env
from tests.test_aws_lasting import DESTROYABLE, destroy, lasting
from tests.test_aws_summary import running_world
from tests.test_aws_upgrade_flow import REPLACE_SG, first_deploy_world

__all__ = ["checkout"]  # the fixture, which pytest finds by its name here

LOG_NAME = re.compile(
    r"\d{4}-\d\d-\d\dT\d\d-\d\d-\d\dZ_123456789012_staging_destroy\.log"
)


def disposable_world(**fields: Any) -> dict[str, Any]:
    return aws_fakes.new_world(
        outputs=dict(DESTROYABLE, lifetime="disposable"),
        existing={"i-test": "terminated"},
        **fields,
    )


def run_logs(checkout: Path) -> list[Path]:
    return sorted((checkout / "infra/runs").glob("*.log"))


def test_each_apply_is_one_named_step_with_terraform_in_the_log(checkout: Path):
    lasting(checkout, lifetime="disposable")

    result, _ = destroy(checkout, disposable_world(), "1\n")

    assert result.returncode == 0, result.stdout + result.stderr
    assert "\nDeleting the server and what it uses...\n" in result.stdout
    assert re.search(
        r"\n  ok: deleted the server and what it uses \(\d+ resources, \d+s\)\n",
        result.stdout,
    ), result.stdout
    assert "\nDeleting the saved data and address...\n" in result.stdout
    # Terraform's own output stays off the screen.
    assert "Apply complete" not in result.stdout + result.stderr
    [log] = run_logs(checkout)
    assert LOG_NAME.fullmatch(log.name), log.name
    assert stat.S_IMODE(log.stat().st_mode) == 0o600
    text = log.read_text()
    assert "$ terraform -chdir=infra apply" in text
    assert "Apply complete!" in text


def test_the_result_and_the_next_action_are_separate(checkout: Path):
    lasting(checkout, lifetime="disposable")

    result, _ = destroy(checkout, disposable_world(), "1\n")

    assert "ok: your deployment is deleted.\n\nTo deploy again, run make aws-up.\n" in (
        result.stdout
    )


def test_a_failed_apply_shows_the_end_of_the_log_and_where_it_is(checkout: Path):
    lasting(checkout, lifetime="disposable")
    world = disposable_world(apply_error="creating EC2 Instance: UnauthorizedOperation")

    result, _ = destroy(checkout, world, "1\n")

    assert result.returncode != 0
    [log] = run_logs(checkout)
    assert "Error: creating EC2 Instance: UnauthorizedOperation" in result.stderr
    # The last line points to the log and the run record, which share a name.
    record = log.with_suffix(".json").relative_to(checkout)
    assert result.stderr.endswith(f"Log and run record: {record}\n\n")


def interrupt(checkout: Path, world: dict[str, Any], times: int):
    """Run aws-destroy, approve its plan, and press Ctrl-C TIMES during the apply."""
    world_file = checkout / "world.json"
    world_file.write_text(json.dumps(world))
    env = dict(
        os.environ,
        **aws_fakes.install(checkout / "bin", world_file),
        PATH=f"{checkout}/bin:{os.environ['PATH']}",
        AWS_PROFILE="test",
    )
    env.pop("GROUNDLINE_AWS_SCRIPT", None)
    env.pop("GROUNDLINE_RUN_LOG", None)
    # A session of its own, so the test can send its Ctrl-C to the whole
    # process group, as a terminal does.
    process = subprocess.Popen(
        [str(checkout / "scripts" / "aws-destroy")],
        cwd=checkout,
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=True,
    )
    assert process.stdin and process.stdout and process.stderr
    process.stdin.write(b"1\n")
    process.stdin.close()
    process.stdin = None  # Keep communicate() from flushing the closed pipe.
    deadline = time.monotonic() + 20
    while not any(
        aws_fakes.APPLY_STARTED in log.read_text() for log in run_logs(checkout)
    ):
        assert time.monotonic() < deadline, "Fake Terraform did not start applying."
        time.sleep(0.05)
    for _ in range(times):
        os.killpg(process.pid, signal.SIGINT)
        time.sleep(0.3)
    out, err = process.communicate(timeout=20)
    return (
        process.returncode,
        out.decode(),
        err.decode(),
        json.loads(world_file.read_text()),
    )


def test_the_first_ctrl_c_lets_terraform_stop_and_says_so(checkout: Path):
    lasting(checkout, lifetime="disposable")

    status, _, err, world = interrupt(checkout, disposable_world(apply_seconds=10), 1)

    assert status == 130, err
    # Terraform got the one Ctrl-C, not one from the terminal and one passed on.
    assert world["apply_interrupts"] == 1
    flat = aws_fakes.flat(err)
    assert (
        "Stopping: Terraform stops once the calls it has made return. Run make "
        "aws-destroy again to carry on. Ctrl-C again stops it at once, which can "
        "leave resources Terraform doesn't know about."
    ) in flat
    assert "canceled partway. Run make aws-destroy again to carry on" in flat


def test_a_second_ctrl_c_stops_terraform_at_once(checkout: Path):
    lasting(checkout, lifetime="disposable")

    status, _, err, world = interrupt(checkout, disposable_world(apply_seconds=10), 2)

    assert status == 130, err
    assert world["apply_interrupts"] == 2
    assert "Stopping at once." in err


def test_ctrl_c_while_the_run_record_is_written_still_writes_it(checkout: Path):
    lasting(checkout, lifetime="disposable")
    world_file = checkout / "world.json"
    world_file.write_text(json.dumps(disposable_world(apply_seconds=10)))
    env = dict(
        os.environ,
        **aws_fakes.install(checkout / "bin", world_file),
        AWS_PROFILE="test",
        NO_COLOR="1",
    )
    env.pop("GROUNDLINE_AWS_SCRIPT", None)
    # A stand-in aws ahead of the fake whose --version takes 2 seconds, so the
    # second Ctrl-C comes while the run record is being written.
    stand_ins = checkout / "stand-ins"
    stand_ins.mkdir()
    aws = stand_ins / "aws"
    aws.write_text(
        "#!/bin/sh\n"
        'if [ "$1" = --version ]; then sleep 2; fi\n'
        f'exec "{checkout}/bin/aws" "$@"\n'
    )
    aws.chmod(0o755)
    env["PATH"] = f"{stand_ins}:{checkout}/bin:{os.environ['PATH']}"
    errors = checkout / "errors"
    with (
        errors.open("wb") as capture,
        subprocess.Popen(
            [str(checkout / "scripts" / "aws-destroy")],
            cwd=checkout,
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=capture,
            start_new_session=True,
        ) as process,
    ):
        assert process.stdin
        process.stdin.write(b"1\n")
        process.stdin.close()
        try:
            deadline = time.monotonic() + 20
            while not any(
                aws_fakes.APPLY_STARTED in log.read_text() for log in run_logs(checkout)
            ):
                assert time.monotonic() < deadline, errors.read_text()
                time.sleep(0.05)
            os.killpg(process.pid, signal.SIGINT)
            while "canceled partway" not in errors.read_text():
                assert time.monotonic() < deadline, errors.read_text()
                time.sleep(0.05)
            time.sleep(0.3)
            os.killpg(process.pid, signal.SIGINT)
            assert process.wait(timeout=20) == 130, errors.read_text()
        finally:
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGKILL)

    shown = errors.read_text()
    [path] = (checkout / "infra/runs").glob("*.json")
    assert shown.endswith(f"Run record: {path.relative_to(checkout)}\n\n")
    run = json.loads(path.read_text())
    assert run["outcome"] == "canceled"
    assert run["tool"]["aws_cli"] == "aws-cli/2.31.0"


def test_ctrl_c_while_the_settings_are_put_back_still_writes_the_record(
    checkout: Path,
):
    # Kept data, so make aws-up keeps the settings to put back if it stops.
    lasting(checkout)
    tfvars = checkout / "infra/terraform.tfvars"
    before = tfvars.read_text()
    world = aws_fakes.new_world(
        data_outputs={
            **aws_fakes.DATA_OUTPUTS,
            "deployment_name": "staging",
            "lifetime": "lasting",
        },
    )
    env = invocation_env(checkout, world, NO_COLOR="1")
    # A stand-in cmp that takes 2 seconds, so Ctrl-C comes while the settings
    # are put back, in an exit action that runs before the run record's.
    putting_back = checkout / "putting-back"
    stand_ins = checkout / "stand-ins"
    stand_ins.mkdir()
    cmp = stand_ins / "cmp"
    cmp.write_text(
        f'#!/bin/sh\ntouch "{putting_back}"\nsleep 2\nexec /usr/bin/cmp "$@"\n'
    )
    cmp.chmod(0o755)
    env["PATH"] = f"{stand_ins}:{env['PATH']}"
    errors = checkout / "errors"
    with (
        errors.open("wb") as capture,
        subprocess.Popen(
            [str(checkout / "scripts" / "aws-up")],
            cwd=checkout,
            env=env,
            # No answer to the summary, so it stops there.
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=capture,
            start_new_session=True,
        ) as process,
    ):
        try:
            deadline = time.monotonic() + 30
            while not putting_back.exists():
                assert process.poll() is None and time.monotonic() < deadline, (
                    errors.read_text()
                )
                time.sleep(0.05)
            os.killpg(process.pid, signal.SIGINT)
            process.wait(timeout=20)
        finally:
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGKILL)

    shown = errors.read_text()
    [path] = (checkout / "infra/runs").glob("*.json")
    assert shown.endswith(f"Run record: {path.relative_to(checkout)}\n\n"), shown
    assert json.loads(path.read_text())["outcome"] == "canceled"
    assert tfvars.read_text() == before


@pytest.mark.parametrize("question", ["running summary", "second plan"])
def test_ctrl_c_at_a_question_records_cancel_and_says_what_exists(
    checkout: Path, question: str
):
    if question == "running summary":
        lasting(checkout)
        script, world = "aws-settings", running_world()
        ready, count, answers = "checks need an API key", 1, b""
        message = "canceled: staging keeps running what it runs now"
    else:
        script, world = "aws-up", first_deploy_world(REPLACE_SG)
        ready, count, answers = "3) Cancel, changing nothing", 2, b"\n1\n"
        message = "canceled: no server was created. Its data volume and address stay"
    env = invocation_env(checkout, world, NO_COLOR="1")
    output = checkout / "output"
    with (
        output.open("wb") as capture,
        subprocess.Popen(
            [str(checkout / "scripts" / script)],
            cwd=checkout,
            env=env,
            stdin=subprocess.PIPE,
            stdout=capture,
            stderr=capture,
            start_new_session=True,
        ) as process,
    ):
        assert process.stdin
        process.stdin.write(answers)
        process.stdin.flush()
        try:
            # Leave stdin open so the last question waits for Ctrl-C.
            deadline = time.monotonic() + 20
            while (shown := output.read_text()).count(ready) < count:
                assert process.poll() is None and time.monotonic() < deadline, shown
                time.sleep(0.05)
            os.killpg(process.pid, signal.SIGINT)
            assert process.wait(timeout=20) == 130, output.read_text()
        finally:
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGKILL)
                process.kill()

    assert message in aws_fakes.flat(output.read_text())
    [path] = (checkout / "infra/runs").glob("*.json")
    run = json.loads(path.read_text())
    assert run["outcome"] == "canceled"
    assert "cancel_note" not in run
    assert (checkout / "infra/terraform.tfvars").exists()
