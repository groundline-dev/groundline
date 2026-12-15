"""make aws-up run again, and make aws-upgrade TO=<commit>.

Run again, make aws-up upgrades a running deployment, a lasting one to the
latest main, after listing the commits it adds; with nothing to change it says
it's already up to date and only checks. make aws-upgrade deploys one commit,
and needs TO=. If an upgrade of a lasting deployment that took a snapshot fails,
it goes back to the commit that ran before without asking, and exits with 1;
not for a 403 from restricted access, not for a disposable deployment, and only
once. A lasting deployment whose data was kept gets a new server from that
data. Canceling says what exists.
"""

import json
import os
import signal
import subprocess
import time
from pathlib import Path
from typing import Any

import pytest

from tests import aws_fakes
from tests.test_aws_access_modes import (
    UPGRADE,
    checkout,
    invocation_env,
    invoke,
    settings,
    stub_children,
)
from tests.test_aws_key_after_approval import KEY, deploy_with_key
from tests.test_aws_lasting import DESTROYABLE, RUNNING, destroy, lasting, upgrade_to

__all__ = ["checkout"]  # the fixture, which pytest finds by its name here

OLD = "b" * 40
NEW = "a" * 40  # what the fake git says every commit is
CREATE_SERVER: dict[str, Any] = {
    "variables": {},
    "resource_changes": [
        {
            "mode": "managed",
            "type": "aws_instance",
            "change": {"actions": ["create"], "after": {}},
        }
    ],
}


def running_world(**fields: Any) -> dict[str, Any]:
    """A lasting deployment running OLD, which main has moved on from."""
    defaults: dict[str, Any] = {
        "outputs": dict(
            RUNNING,
            git_ref=OLD,
            access_mode="unrestricted",
            app_url="https://203.0.113.7",
            repository_url="https://github.com/groundline-dev/groundline.git",
        ),
        "existing": {"i-test": "running"},
        "newer_commit": True,
    }
    defaults.update(fields)
    return aws_fakes.new_world(**defaults)


def stand_ins(checkout: Path, deploys: list[str], checks: list[str]):
    """Stand-in aws-deploy and aws-smoke-test. Each aws-deploy run does the
    next of DEPLOYS: ok, or fail, after taking a snapshot if it says so. Each
    check does the next of CHECKS: ok, fail, or 403."""
    (checkout / "deploy-actions").write_text("\n".join(deploys) + "\n")
    (checkout / "check-actions").write_text("\n".join(checks) + "\n")
    take_turn = (
        'n=$(( $(cat "{counter}" 2>/dev/null || echo 0) + 1 ))\n'
        'echo "$n" >"{counter}"\n'
        'action="$(sed -n "${{n}}p" "{actions}")"\n'
    )
    record = (
        'jq "{change}" "$GROUNDLINE_RUN_STATE" >"$GROUNDLINE_RUN_STATE.next" '
        '&& mv "$GROUNDLINE_RUN_STATE.next" "$GROUNDLINE_RUN_STATE"'
    )
    (checkout / "scripts/aws-deploy").write_text(
        "#!/bin/bash\n"
        + take_turn.format(
            counter=checkout / "deploy-count", actions=checkout / "deploy-actions"
        )
        + 'echo "$REF approved=${GROUNDLINE_PREAPPROVED:-}'
        + ' rolls_back=${GROUNDLINE_ROLLS_BACK:-}"'
        + f' >>"{checkout}/deploys"\n'
        + 'case "$action" in *snapshot*) '
        + record.format(
            change='.result.snapshot = \\"snap-1\\"'
            ' | .result.server_changing = \\"yes\\"'
        )
        + " ;; esac\n"
        + 'case "$action" in *fail*) exit 1 ;; esac\n'
    )
    (checkout / "scripts/aws-smoke-test").write_text(
        "#!/bin/bash\n"
        + take_turn.format(
            counter=checkout / "check-count", actions=checkout / "check-actions"
        )
        + 'case "$action" in\n'
        + "  ok) exit 0 ;;\n"
        + "  403) "
        + record.format(change='.result.access_denied = \\"yes\\"')
        + "; exit 1 ;;\n"
        + "  *) exit 1 ;;\n"
        + "esac\n"
    )


def deploys(checkout: Path) -> list[list[str]]:
    path = checkout / "deploys"
    return (
        [line.split() for line in path.read_text().splitlines()]
        if path.exists()
        else []
    )


def record(checkout: Path) -> dict[str, Any]:
    [path] = sorted((checkout / "infra/runs").glob("*.json"))
    return json.loads(path.read_text())


# --- Running again ---


def test_already_up_to_date_asks_nothing_and_only_checks(checkout: Path):
    lasting(checkout)
    stub_children(checkout)
    world = running_world(
        outputs=dict(
            running_world()["outputs"],
            git_ref=NEW,
            budget_alert_email="alerts@example.com",
            budget_amount="35.00",
        ),
        ssm_replies=[{"when": aws_fakes.COMMIT_PROBE, "stdout": f"finished {NEW}\n"}],
    )

    # No input at all: a question would fail for want of an answer.
    result, world = invoke(checkout, "aws-up", world)

    assert result.returncode == 0, result.stdout + result.stderr
    shown = aws_fakes.flat(result.stdout)
    assert (
        "ok: Already up to date: staging runs the latest main, aaaaaaa, with your "
        "access, app settings, budget and email alerts."
    ) in shown
    assert (
        "Other changes to infra/terraform.tfvars, such as instance_type, wait for "
        "the next upgrade. REF=aaaaaaa make aws-deploy applies them now."
    ) in shown
    assert "Checking the running server, without calling the model." in shown
    assert (
        "ok: staging is up and running at https://203.0.113.7, on commit aaaaaaa "
        "(already up to date)."
    ) in shown
    assert not (checkout / "aws-deploy-called").exists()
    assert (checkout / "aws-smoke-test-called").exists()
    [probe] = world["commands"]
    assert aws_fakes.COMMIT_PROBE in probe["script"]
    assert not any("plan" in call for call in world["calls"])


@pytest.mark.parametrize(
    ("reply", "reason"),
    [
        (
            f"unfinished {NEW} {OLD}\n",
            "The upgrade to aaaaaaa didn't finish, or is still running.",
        ),
        (
            f"finished {OLD}\n",
            "The server runs bbbbbbb, but Terraform recorded aaaaaaa.",
        ),
    ],
    ids=["unfinished", "finished an older commit"],
)
def test_server_commit_disagreement_triggers_an_upgrade(
    checkout: Path, reply: str, reason: str
):
    lasting(checkout, name="alice", lifetime="disposable")
    stand_ins(checkout, ["ok"], ["ok"])
    world = running_world(
        outputs=dict(running_world()["outputs"], git_ref=NEW, lifetime="disposable"),
        ssm_replies=[{"when": aws_fakes.COMMIT_PROBE, "stdout": reply}],
    )

    result, world = invoke(checkout, "aws-up", world)

    assert result.returncode == 0, result.stdout + result.stderr
    assert reason in aws_fakes.flat(result.stdout).split("Step 2 of 3")[0]
    assert "Already up to date" not in result.stdout
    assert deploys(checkout) == [[NEW, "approved=", "rolls_back="]]
    assert len(world["commands"]) == 1


def test_a_failed_commit_probe_warns_and_uses_terraform(checkout: Path):
    lasting(checkout)
    stub_children(checkout)
    world = running_world(
        outputs=dict(running_world()["outputs"], git_ref=NEW),
        ssm_replies=[
            {
                "when": aws_fakes.COMMIT_PROBE,
                "status": "Failed",
                "stdout": f"finished {OLD}\n",
            }
        ],
    )

    result, _ = invoke(checkout, "aws-up", world)

    assert result.returncode == 0, result.stdout + result.stderr
    assert (
        aws_fakes.flat(result.stderr).count(
            "warning: couldn't ask the server which commit it runs. "
            "Using Terraform's record."
        )
        == 1
    )
    assert "Already up to date" in result.stdout
    assert not (checkout / "aws-deploy-called").exists()
    assert (checkout / "aws-smoke-test-called").exists()


@pytest.mark.parametrize(
    ("email", "budget", "deploy"),
    [
        ("old@example.com", "35", True),
        ("alerts@example.com", "40", True),
        ("", "", False),
    ],
    ids=["email differs", "budget differs", "outputs are empty"],
)
def test_budget_and_email_outputs_are_compared_when_available(
    checkout: Path, email: str, budget: str, deploy: bool
):
    lasting(checkout)
    stub_children(checkout)
    world = running_world(
        outputs=dict(
            running_world()["outputs"],
            git_ref=NEW,
            budget_alert_email=email,
            budget_amount=budget,
        ),
    )

    result, _ = invoke(checkout, "aws-up", world)

    assert result.returncode == 0, result.stdout + result.stderr
    assert (checkout / "aws-deploy-called").exists() == deploy
    assert ("Already up to date" in result.stdout) == (not deploy)


@pytest.mark.parametrize("unfinished", [False, True], ids=["finished", "unfinished"])
def test_status_reports_the_server_commit_in_the_deadline_call(
    checkout: Path, unfinished: bool
):
    lasting(checkout)
    reply = f"unfinished {NEW} {OLD}" if unfinished else f"finished {OLD}"
    world = running_world(
        outputs=dict(running_world()["outputs"], git_ref=NEW),
        ssm_replies=[{"when": aws_fakes.COMMIT_PROBE, "stdout": f"{reply}\nnone\n"}],
    )

    result, world = invoke(checkout, "aws-status", world)

    [probe] = world["commands"]
    assert (
        aws_fakes.COMMIT_PROBE in probe["script"] and "terminate-at" in probe["script"]
    )
    if unfinished:
        assert result.returncode == 1, result.stdout + result.stderr
        assert "The last commit it finished applying was bbbbbbb." in aws_fakes.flat(
            result.stdout
        )
        assert (
            "the upgrade to aaaaaaa didn't finish, or is still running. "
            "Run make aws-up to apply the upgrade." in aws_fakes.flat(result.stderr)
        )
        assert result.stderr.endswith("Needs attention: see above.\n\n")
    else:
        assert result.returncode == 0, result.stdout + result.stderr
        assert "all good: the server is running bbbbbbb." in result.stdout
        assert "aaaaaaa" not in result.stdout


@pytest.mark.parametrize(
    ("reply", "says"),
    [
        (
            f"unfinished {NEW} {OLD}\n",
            "the upgrade to aaaaaaa didn't finish, or is still running. "
            "Run make aws-up to apply the upgrade.",
        ),
        (
            "starting\n",
            "the server is still starting for the first time. Try again shortly.",
        ),
        ("failed\n", "the server's first start failed. Run make aws-up to retry."),
    ],
    ids=["unfinished", "starting", "failed"],
)
def test_status_and_settings_give_the_same_reason_for_a_server_that_isnt_ready(
    checkout: Path, reply: str, says: str
):
    lasting(checkout)
    world = running_world(
        ssm_replies=[{"when": aws_fakes.COMMIT_PROBE, "stdout": f"{reply}none\n"}],
    )

    status, _ = invoke(checkout, "aws-status", world)
    settings_run, _ = invoke(checkout, "aws-settings", world)

    for result in (status, settings_run):
        assert result.returncode == 1, result.stdout + result.stderr
        assert f"error: {says}" in aws_fakes.flat(result.stderr)
    assert status.stderr.endswith("Needs attention: see above.\n\n")


def test_status_says_when_the_server_cant_say_which_commit_it_runs(checkout: Path):
    lasting(checkout)
    world = running_world(
        ssm_replies=[{"when": aws_fakes.COMMIT_PROBE, "status": "Failed"}],
    )

    result, _ = invoke(checkout, "aws-status", world)

    assert result.returncode == 1, result.stdout + result.stderr
    assert (
        "error: couldn't ask the server which commit it runs. If it just started, "
        "try again shortly."
    ) in aws_fakes.flat(result.stderr)


def test_a_failed_rollback_gives_the_shared_reason_for_an_unfinished_upgrade(
    checkout: Path,
):
    lasting(checkout)
    stand_ins(checkout, ["snapshot", "ok", "ok"], ["fail", "fail", "fail"])
    world = running_world(
        ssm_replies=[
            {"when": aws_fakes.COMMIT_PROBE, "stdout": f"unfinished {NEW} {OLD}\n"}
        ],
    )

    result, _ = invoke(checkout, "aws-up", world)

    assert result.returncode == 1
    assert (
        "going back to bbbbbbb failed too. It stopped after one try. The upgrade to "
        "aaaaaaa didn't finish, or is still running."
    ) in aws_fakes.flat(result.stderr)


UNCOMMITTED = "You have uncommitted changes."
UNPUSHED = "isn't pushed yet"


@pytest.mark.parametrize(
    ("running_ref", "answers"),
    [(NEW, ""), (OLD, "n\n"), (OLD, "\n\n")],
    ids=["up to date", "no to uncommitted changes", "yes to both"],
)
def test_a_dirty_unpushed_branch_is_asked_about_only_when_deploying(
    checkout: Path, running_ref: str, answers: str
):
    """Uncommitted changes come first, then the push, and only when the run
    deploys: an up-to-date run asks nothing, and no to the first pushes
    nothing."""
    lasting(checkout, name="alice", lifetime="disposable")
    stub_children(checkout)
    world = running_world(branch="topic", uncommitted_changes=True, unpushed=True)
    world["outputs"].update(git_ref=running_ref, lifetime="disposable")

    result, _ = invoke(checkout, "aws-up", world, answers)

    shown = aws_fakes.flat(result.stdout + result.stderr)
    pushes = checkout / "git-pushes"
    if running_ref == NEW:
        assert result.returncode == 0, shown
        assert "Already up to date" in shown
        assert UNCOMMITTED not in shown
        assert UNPUSHED not in shown
        assert not pushes.exists()
        assert not (checkout / "aws-deploy-called").exists()
        assert (checkout / "aws-smoke-test-called").exists()
    elif answers == "n\n":
        assert result.returncode != 0, shown
        assert UNCOMMITTED in shown
        assert "commit your changes, then run make aws-up again" in shown
        assert UNPUSHED not in shown
        assert not pushes.exists()
        assert not (checkout / "aws-deploy-called").exists()
    else:
        assert result.returncode == 0, shown
        assert shown.index(UNCOMMITTED) < shown.index(UNPUSHED)
        assert pushes.read_text() == "push --set-upstream origin topic\n"
        assert (checkout / "aws-deploy-called").exists()


def test_an_upgrade_lists_the_commits_it_adds(checkout: Path):
    lasting(checkout)
    stub_children(checkout)
    commits = [f"{index:07x} change number {index}" for index in range(12)]
    world = running_world(commit_log=commits)

    result, _ = invoke(checkout, "aws-up", world)

    assert result.returncode == 0, result.stdout + result.stderr
    shown = aws_fakes.flat(result.stdout)
    assert (
        "staging is a lasting deployment running bbbbbbb. Upgrading it to the latest "
        "main, aaaaaaa, adds 12 commits:"
    ) in shown
    assert "0000009 change number 9" in shown
    assert "000000a change number 10" not in shown
    assert "and 2 more" in shown
    assert "Waiting for the upgraded app to answer" in shown
    assert "make aws-upgrade TO=<commit>" in shown
    assert (
        "ok: staging is up and running at https://203.0.113.7, on commit aaaaaaa."
        in shown
    )


def test_upgrading_without_to_says_how_to_upgrade_to_the_latest(checkout: Path):
    lasting(checkout)

    result, _ = invoke(checkout, "aws-upgrade", running_world())

    assert result.returncode == 2
    assert (
        "make aws-upgrade needs TO=<commit>. To upgrade to the latest, run make aws-up."
        in aws_fakes.flat(result.stderr)
    )
    assert not (checkout / "infra/runs").exists()


@pytest.mark.parametrize(
    ("newer", "says"),
    [
        (True, "it goes back to bbbbbbb automatically"),
        # With no snapshot yet, even an older commit takes one.
        (False, "aaaaaaa is an older commit. It takes a snapshot of its data first"),
    ],
)
def test_upgrading_to_a_commit_is_recorded_as_chosen(
    checkout: Path, newer: bool, says: str
):
    lasting(checkout)
    stub_children(checkout)

    # The fake git says main doesn't have a newer commit, so it asks for the
    # deployment's name.
    result, _ = invoke(
        checkout,
        upgrade_to(checkout, "4f1e2a9"),
        running_world(newer_commit=newer),
        "staging\n",
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert says in aws_fakes.flat(result.stdout)
    [path] = (checkout / "infra/runs").glob("*.json")
    assert path.name.endswith("_staging_upgrade.json")
    run = json.loads(path.read_text())
    assert run["command"] == "upgrade"
    assert run["decisions"]["git_ref"] == {
        "value": NEW,
        "name": "4f1e2a9",
        "source": "chosen",
    }


def test_upgrading_to_a_commit_finds_the_deployment_without_a_settings_file(
    checkout: Path,
):
    stub_children(checkout)
    # No infra/terraform.tfvars, but this folder's state holds staging, running.
    world = running_world(
        data_outputs={
            **aws_fakes.DATA_OUTPUTS,
            "deployment_name": "staging",
            "lifetime": "lasting",
        },
    )

    result, _ = invoke(checkout, upgrade_to(checkout, "4f1e2a9"), world, "staging\n")

    assert result.returncode == 0, result.stdout + result.stderr
    assert "no deployment to upgrade" not in result.stderr
    assert (
        "this folder's deployment in Test project (123456789012) is staging"
        in aws_fakes.flat(result.stdout)
    )
    assert (checkout / "aws-deploy-called").exists()
    assert (
        'deployment_name = "staging"'
        in (checkout / "infra/terraform.tfvars").read_text()
    )


def test_upgrading_to_a_commit_with_nothing_deployed_says_to_run_aws_up(
    checkout: Path,
):
    stub_children(checkout)

    result, _ = invoke(
        checkout, upgrade_to(checkout, "4f1e2a9"), aws_fakes.new_world(data_outputs={})
    )

    assert result.returncode == 1, result.stdout + result.stderr
    assert (
        "there's no deployment to upgrade yet: run make aws-up first"
        in aws_fakes.flat(result.stderr)
    )
    assert not (checkout / "aws-deploy-called").exists()
    assert not (checkout / "infra/terraform.tfvars").exists()


# --- Going back after a failed upgrade ---


@pytest.mark.parametrize(
    ("deploy_actions", "check_actions"),
    [(["snapshot", "ok"], ["fail", "ok"]), (["snapshot fail", "ok"], ["ok"])],
    ids=["check fails", "upgrade step fails"],
)
def test_a_failed_upgrade_goes_back_without_asking(
    checkout: Path, deploy_actions: list[str], check_actions: list[str]
):
    lasting(checkout)
    stand_ins(checkout, deploy_actions, check_actions)

    result, _ = invoke(checkout, "aws-up", running_world())

    assert result.returncode == 1, result.stdout + result.stderr
    # The upgrade, which may go back, then back to OLD, approved already.
    assert deploys(checkout) == [
        [NEW, "approved=", "rolls_back=yes"],
        [OLD, "approved=yes", "rolls_back="],
    ]
    assert (
        "error: went back to bbbbbbb: the upgrade to aaaaaaa failed. If aaaaaaa "
        "changed the database, bbbbbbb may not work with it. The snapshot snap-1 from "
        "before the upgrade is kept"
    ) in aws_fakes.flat(result.stderr)
    run = record(checkout)
    assert run["outcome"] == "rolled-back"
    assert run["result"]["rolled_back_to"] == OLD


def test_a_403_from_restricted_access_doesnt_go_back(checkout: Path):
    lasting(checkout)
    stand_ins(checkout, ["snapshot"], ["403"])

    result, _ = invoke(checkout, "aws-up", running_world())

    assert result.returncode == 1
    assert deploys(checkout) == [[NEW, "approved=", "rolls_back=yes"]]
    assert "That isn't the upgrade's fault, so it didn't go back." in (
        aws_fakes.flat(result.stderr)
    )
    assert record(checkout)["outcome"] == "failed"


def test_a_failed_upgrade_goes_back_to_the_last_finished_commit(checkout: Path):
    lasting(checkout)
    stand_ins(checkout, ["snapshot fail", "ok"], ["ok"])
    world = running_world(
        outputs=dict(running_world()["outputs"], git_ref=NEW),
        ssm_replies=[
            {"when": aws_fakes.COMMIT_PROBE, "stdout": f"unfinished {NEW} {OLD}\n"}
        ],
    )

    result, _ = invoke(checkout, "aws-up", world)

    assert result.returncode == 1, result.stdout + result.stderr
    assert deploys(checkout) == [
        [NEW, "approved=", "rolls_back=yes"],
        [OLD, "approved=yes", "rolls_back="],
    ]
    assert record(checkout)["result"]["rolled_back_to"] == OLD


def test_a_failed_rollback_stops_and_names_the_server_commit(checkout: Path):
    lasting(checkout)
    stand_ins(checkout, ["snapshot", "ok", "ok"], ["fail", "fail", "fail"])
    world = running_world(
        outputs=dict(running_world()["outputs"], git_ref=NEW),
        ssm_replies=[{"when": aws_fakes.COMMIT_PROBE, "stdout": f"finished {OLD}\n"}],
    )

    result, world = invoke(checkout, "aws-up", world)

    assert result.returncode == 1
    assert len(deploys(checkout)) == 2
    assert (
        len([c for c in world["commands"] if aws_fakes.COMMIT_PROBE in c["script"]])
        == 2
    )
    assert (
        "going back to bbbbbbb failed too. It stopped after one try. "
        "The server runs bbbbbbb." in aws_fakes.flat(result.stderr)
    )
    run = record(checkout)
    assert run["outcome"] == "failed"
    assert run["result"]["rollback"] == "failed"


def test_a_disposable_deployment_doesnt_go_back(checkout: Path):
    lasting(checkout, name="alice", lifetime="disposable")
    stand_ins(checkout, ["snapshot"], ["fail"])
    world = running_world()
    world["outputs"]["lifetime"] = "disposable"

    result, _ = invoke(checkout, "aws-up", world)

    assert result.returncode == 1
    assert deploys(checkout) == [[NEW, "approved=", "rolls_back="]]
    assert "went back" not in result.stderr


def test_an_upgrade_that_stops_before_its_snapshot_doesnt_go_back(checkout: Path):
    lasting(checkout)
    stand_ins(checkout, ["fail"], [])

    result, _ = invoke(checkout, "aws-up", running_world())

    assert result.returncode == 1
    assert len(deploys(checkout)) == 1


def test_a_failed_key_store_after_the_snapshot_doesnt_go_back(checkout: Path):
    lasting(checkout)
    (checkout / ".env").write_text("ANTHROPIC_API_KEY=sk-ant-api03-a-new-one\n")
    world = running_world(plan=CREATE_SERVER, put_parameter_error="AccessDenied")

    result, world = invoke(checkout, "aws-up", world, "\n1\n", REPLACE_KEY="1")

    assert result.returncode != 0
    shown = aws_fakes.flat(result.stdout + result.stderr)
    assert "couldn't store your Anthropic API key" in shown
    assert "went back" not in shown
    assert not applies(world)
    run = record(checkout)
    assert run["outcome"] == "failed"
    assert run["result"]["snapshot"] in world["snapshots"]
    assert "rollback" not in run["result"]


def test_an_older_commit_that_fails_says_how_to_go_forward_again(checkout: Path):
    lasting(checkout)
    stand_ins(checkout, ["ok"], ["fail"])

    result, _ = invoke(
        checkout, upgrade_to(checkout, "1c9e5b2"), running_world(newer_commit=False)
    )

    assert result.returncode == 1
    assert len(deploys(checkout)) == 1
    assert (
        "It didn't go back, because this moved to an older commit. To go back "
        "to bbbbbbb, run make aws-upgrade TO=bbbbbbb."
    ) in aws_fakes.flat(result.stderr)


def test_ctrl_c_during_the_in_place_upgrade_doesnt_go_back(checkout: Path):
    # A lasting deployment moving forward takes a snapshot first, so a failed
    # upgrade would go back; Ctrl-C while aws-deploy waits for the upgrade on
    # the server only stops the waiting.
    lasting(checkout)
    sent = checkout / "upgrade-sent"
    world = running_world(
        upgrade_sent_marker=str(sent),
        # Still upgrading when Ctrl-C comes.
        ssm_replies=[{"when": "infra/server/apply", "status": "InProgress"}],
    )
    env = invocation_env(checkout, world, NO_COLOR="1")
    out_file, err_file = checkout / "stdout", checkout / "stderr"
    # Approve the upgrade.
    answers = checkout / "answers"
    answers.write_text(UPGRADE)
    with (
        answers.open("rb") as answer,
        out_file.open("wb") as out,
        err_file.open("wb") as err,
        subprocess.Popen(
            [str(checkout / "scripts" / "aws-up")],
            cwd=checkout,
            env=env,
            stdin=answer,
            stdout=out,
            stderr=err,
            # A session of its own, so Ctrl-C goes to the whole process group,
            # as a terminal sends it.
            start_new_session=True,
        ) as process,
    ):
        try:
            deadline = time.monotonic() + 30
            while not sent.exists():
                assert process.poll() is None and time.monotonic() < deadline, (
                    out_file.read_text() + err_file.read_text()
                )
                time.sleep(0.05)
            os.killpg(process.pid, signal.SIGINT)
            status = process.wait(timeout=30)
        finally:
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGKILL)
    shown = aws_fakes.flat(out_file.read_text() + err_file.read_text())
    world = json.loads((checkout / "world.json").read_text())

    assert status == 130, shown
    assert (
        "stopped waiting. The server keeps upgrading to aaaaaaa on its own, and a "
        "retry waits for it"
    ) in shown
    assert "Going back" not in shown and "went back" not in shown
    # One upgrade, and no second deploy to go back.
    upgrades = [c for c in world["commands"] if "infra/server/apply" in c["script"]]
    assert len(upgrades) == 1
    run = record(checkout)
    assert run["outcome"] == "canceled"
    # It could have gone back: the snapshot was taken and the server changing.
    assert run["result"]["snapshot"] in world["snapshots"]
    assert run["result"]["server_changing"] == "yes"
    assert "rolled_back_to" not in run["result"]


# --- Ctrl-C once the server has changed ---

# A stand-in check that presses Ctrl-C in make aws-up, as a terminal would.
INTERRUPTED_CHECK = '#!/bin/sh\nkill -INT "$PPID"\nexit 130\n'


@pytest.mark.parametrize("server", ["new", "upgraded"])
def test_ctrl_c_during_the_check_says_what_the_server_runs_now(
    checkout: Path, server: str
):
    lasting(checkout)
    (checkout / "scripts/aws-smoke-test").write_text(INTERRUPTED_CHECK)
    if server == "new":
        # make aws-destroy kept the data; this run makes a new server on it.
        url = "https://203.0.113.9"
        world = aws_fakes.new_world(
            plan=CREATE_SERVER,
            pending_outputs={
                "instance_id": "i-new",
                "auto_terminate_hours": "0",
                "app_url": url,
            },
        )
        # Keep the settings, then make the changes.
        answers, before = "\n1\n", "no server was started"
    else:
        url, world = "https://203.0.113.7", running_world()
        # Approve the upgrade.
        answers, before = UPGRADE, "keeps running what it runs now"

    result, world = invoke(checkout, "aws-up", world, answers)

    assert result.returncode == 130, result.stdout + result.stderr
    shown = aws_fakes.flat(result.stderr)
    assert (
        f"stopped checking: staging runs aaaaaaa at {url}; make aws-smoke checks it."
    ) in shown
    assert before not in shown
    run = record(checkout)
    assert run["outcome"] == "canceled"
    assert run["result"]["commit"] == NEW
    assert run["result"]["app_url"] == url


def test_an_upgrade_by_aws_up_restarts_a_disposable_servers_time_limit(
    checkout: Path,
):
    lasting(checkout, name="alice", lifetime="disposable")
    (checkout / "scripts/aws-smoke-test").write_text("#!/bin/sh\n")
    world = running_world()
    world["outputs"].update(lifetime="disposable", auto_terminate_hours="8")

    result, world = invoke(checkout, "aws-up", world, UPGRADE)

    assert result.returncode == 0, result.stdout + result.stderr
    [upgrade] = [
        c["script"] for c in world["commands"] if "infra/server/apply" in c["script"]
    ]
    steps = json.loads(upgrade)["commands"][0]
    assert "3600)) >/var/lib/groundline/terminate-at.new" in steps


# --- A lasting deployment's kept data ---


def test_kept_data_gets_a_new_server_with_the_saved_settings(checkout: Path):
    lasting(checkout)
    stub_children(checkout)
    runs = checkout / "infra/runs"
    runs.mkdir(parents=True)
    (runs / "2026-11-12T10-00-00Z_123456789012_staging_destroy.json").write_text(
        json.dumps({"outcome": "succeeded", "finished_at": "2026-11-12T10:03:00Z"})
    )

    # make aws-destroy kept the data; no server runs. Enter keeps the settings.
    result, _ = invoke(checkout, "aws-up", aws_fakes.new_world(), "\n")

    assert result.returncode == 0, result.stdout + result.stderr
    shown = aws_fakes.flat(result.stdout)
    assert (
        "staging has no server. Its data volume and address were kept on 2026-11-12"
        in (shown)
    )
    assert "Deployment name staging (can't change once the deployment exists)" in shown
    assert "1) Email alerts to alerts@example.com" in shown
    assert "using the Anthropic API key stored for staging" in shown
    assert (
        "This creates a new server for staging and reattaches its kept data and "
        "address (kept since 2026-11-12)."
    ) in shown
    assert "A new server takes about 5 to 10 minutes to start." in shown
    assert (checkout / "aws-deploy-called").exists()


def test_a_canceled_destroy_keeps_the_previous_destroy_date(checkout: Path):
    lasting(checkout)
    runs = checkout / "infra/runs"
    runs.mkdir(parents=True)
    for day, outcome in ((12, "succeeded"), (13, "canceled")):
        (
            runs / f"2026-11-{day}T10-00-00Z_123456789012_staging_destroy.json"
        ).write_text(
            json.dumps({"outcome": outcome, "finished_at": f"2026-11-{day}T10:03:00Z"})
        )

    result, _ = invoke(checkout, "aws-up", aws_fakes.new_world())

    assert result.returncode == 1
    assert "Its data volume and address were kept on 2026-11-12" in aws_fakes.flat(
        result.stdout
    )


# --- Canceling says what exists ---


@pytest.mark.parametrize(
    ("fields", "says"),
    [
        (
            {
                "outputs": {**RUNNING, "access_mode": "unrestricted"},
                "existing": {"i-test": "running"},
            },
            "canceled: staging keeps running what it runs now",
        ),
        ({}, "canceled: no server was started. staging's data and address are"),
        ({"data_outputs": {}}, "canceled: nothing was created."),
    ],
    ids=["running", "kept data", "nothing"],
)
def test_canceling_the_plan_says_what_exists(
    checkout: Path, fields: dict[str, Any], says: str
):
    lasting(checkout)
    world = aws_fakes.new_world(plan=CREATE_SERVER, **fields)

    result, world = invoke(checkout, "aws-deploy", world, "3\n")

    assert result.returncode != 0
    assert says in aws_fakes.flat(result.stderr), result.stdout + result.stderr
    assert not any("apply" in call for call in world["calls"])


def test_canceling_after_a_disposable_server_expired_says_none_was_started(
    checkout: Path,
):
    # Its server terminated itself at its time limit, and its data volume went
    # with it, so the first plan makes a new one.
    lasting(checkout, lifetime="disposable")
    world = aws_fakes.new_world(
        data_plan=CREATE_DATA,
        plan=CREATE_SERVER,
        outputs={**RUNNING, "access_mode": "restricted"},
        existing={"i-test": "terminated"},
    )

    result, world = invoke(checkout, "aws-deploy", world, "3\n")

    assert result.returncode != 0
    assert "canceled: no server was started." in aws_fakes.flat(result.stderr), (
        result.stdout + result.stderr
    )


# --- A server that's stopped, or that AWS can't describe ---


@pytest.mark.parametrize("script", ["aws-status", "aws-settings"])
def test_a_stopped_server_says_how_to_start_or_remove_it(checkout: Path, script: str):
    lasting(checkout)
    world = running_world(existing={"i-test": "stopped"})

    result, world = invoke(checkout, script, world)

    assert result.returncode != 0, result.stdout + result.stderr
    assert (
        "the server (i-test) is stopped: start it in the EC2 console, or run make "
        "aws-destroy to remove it."
    ) in aws_fakes.flat(result.stderr)
    assert "make aws-deploy" not in result.stderr
    assert not world["commands"]


@pytest.mark.parametrize("script", ["aws-up", "aws-deploy"])
def test_a_stopped_server_stops_before_anything_changes(checkout: Path, script: str):
    lasting(checkout)
    if script == "aws-up":
        stub_children(checkout)
    tfvars = checkout / "infra/terraform.tfvars"
    before = tfvars.read_bytes()
    world = running_world(existing={"i-test": "stopped"})

    result, world = invoke(checkout, script, world)

    assert result.returncode == 1, result.stdout + result.stderr
    assert (
        "error: staging's server (i-test) is stopped: start it in the EC2 console "
        "and run make aws-up again, or run make aws-destroy to remove it."
    ) in aws_fakes.flat(result.stderr)
    assert tfvars.read_bytes() == before
    assert not (checkout / "aws-deploy-called").exists()
    assert not any(c[0] == "terraform" and "plan" in c for c in world["calls"])
    assert not world["commands"]
    assert not world["snapshots"]


def test_a_failed_server_check_stops_instead_of_offering_kept_data(checkout: Path):
    lasting(checkout)
    stub_children(checkout)
    tfvars = checkout / "infra/terraform.tfvars"
    before = tfvars.read_bytes()
    world = running_world(describe_instances_error="RequestLimitExceeded")

    # Enter would keep the kept data's settings and deploy, if they were shown.
    result, _ = invoke(checkout, "aws-up", world, "\n")

    assert result.returncode == 1, result.stdout + result.stderr
    shown = aws_fakes.flat(result.stderr)
    assert (
        "error: couldn't check the server (i-test): An error occurred "
        "(RequestLimitExceeded) when calling the DescribeInstances operation: rate "
        "exceeded. Nothing was changed; try again."
    ) in shown
    assert "has no server" not in result.stdout
    assert "settings, as saved" not in result.stdout
    assert not (checkout / "aws-deploy-called").exists()
    assert tfvars.read_bytes() == before


def test_a_failed_server_check_stops_destroy_before_deleting_anything(
    checkout: Path,
):
    lasting(checkout)
    world = aws_fakes.new_world(
        outputs=DESTROYABLE,
        existing={"i-test": "running"},
        describe_instances_error="RequestLimitExceeded",
    )

    # An answer that would approve deleting, if it were asked.
    result, world = destroy(checkout, world, "1\n")

    assert result.returncode == 1, result.stdout + result.stderr
    shown = aws_fakes.flat(result.stderr)
    assert (
        "error: couldn't check the server (i-test): An error occurred "
        "(RequestLimitExceeded) when calling the DescribeInstances operation: rate "
        "exceeded. Nothing was deleted; try again."
    ) in shown
    assert not any(c[0] == "terraform" and "plan" in c for c in world["calls"])
    assert world["existing"] == {"i-test": "running"}


FAILED_CHECK = (
    "couldn't check the server (i-test): An error occurred (RequestLimitExceeded) "
    "when calling the DescribeInstances operation: rate exceeded"
)


@pytest.mark.parametrize(
    ("script", "says"),
    [
        ("aws-status", f"error: {FAILED_CHECK}"),
        # Its own check, after the one of what exists.
        ("aws-deploy", f"error: {FAILED_CHECK}. Nothing was changed; try again."),
        # The check that the server is gone, after deleting it.
        ("aws-destroy", f"error: {FAILED_CHECK}"),
    ],
)
def test_a_failed_server_check_reads_the_same_in_each_script(
    checkout: Path, script: str, says: str
):
    lasting(checkout)
    world = running_world(
        describe_instances_error="RequestLimitExceeded",
        describe_instances_error_after=0 if script == "aws-status" else 1,
    )
    if script == "aws-destroy":
        world["outputs"] = DESTROYABLE

    # Approves deleting for aws-destroy; aws-deploy stops before asking.
    result, _ = invoke(checkout, script, world, "1\n")

    assert result.returncode == 1, result.stdout + result.stderr
    assert says in aws_fakes.flat(result.stderr)


WARNING = "warning: the AWS CLI found a newer version of itself"


def invoke_with_warnings(
    checkout: Path, script: str, world: dict[str, Any], answer: str = ""
):
    """invoke, with a stand-in aws ahead of the fake on PATH that prints a
    warning on its error output before each call, as the AWS CLI can even
    when the call works."""
    env = invocation_env(checkout, world)
    stand_ins = checkout / "stand-ins"
    stand_ins.mkdir()
    aws = stand_ins / "aws"
    aws.write_text(f'#!/bin/sh\necho "{WARNING}" >&2\nexec "{checkout}/bin/aws" "$@"\n')
    aws.chmod(0o755)
    env["PATH"] = f"{stand_ins}:{env['PATH']}"
    result = subprocess.run(
        [str(checkout / "scripts" / script)],
        cwd=checkout,
        env=env,
        input=answer,
        text=True,
        capture_output=True,
        timeout=30,
    )
    return result, json.loads((checkout / "world.json").read_text())


def test_an_aws_warning_doesnt_change_what_status_reads(checkout: Path):
    lasting(checkout)
    probe = {"when": aws_fakes.COMMIT_PROBE, "stdout": f"finished {OLD}\nnone\n"}
    world = running_world(ssm_replies=[probe])

    result, _ = invoke_with_warnings(checkout, "aws-status", world)

    assert result.returncode == 0, result.stdout + result.stderr
    shown = aws_fakes.flat(result.stdout)
    assert "The server (i-test) is running in Test project (123456789012) at" in shown
    assert WARNING not in result.stdout


def test_an_aws_warning_doesnt_make_a_running_server_look_like_kept_data(
    checkout: Path,
):
    lasting(checkout)
    probe = {"when": aws_fakes.COMMIT_PROBE, "stdout": f"unfinished {NEW} {OLD}\n"}

    # No answer: it asks before upgrading, and cancels.
    world = on_new(ssm_replies=[probe])
    result, _ = invoke_with_warnings(checkout, "aws-deploy", world)

    assert result.returncode == 1, result.stdout + result.stderr
    assert "Checking that no other deploy is changing your server (i-test)" in (
        result.stdout
    )
    assert "canceled: staging keeps running what it runs now" in result.stderr
    assert "no server was created" not in result.stderr


# --- Replacing the Anthropic API key ---


def test_replace_key_asks_for_a_new_one_and_upgrades(checkout: Path):
    lasting(checkout)
    (checkout / ".env").write_text("ANTHROPIC_API_KEY=sk-ant-api03-a-new-one\n")
    (checkout / "scripts/aws-deploy").write_text(
        f'#!/bin/bash\nenv >"{checkout}/deploy-env"\ncat <&3 >/dev/null\n'
    )
    (checkout / "scripts/aws-smoke-test").write_text("#!/bin/sh\n")
    world = running_world(outputs=dict(running_world()["outputs"], git_ref=NEW))

    # Use the key from .env.
    result, _ = invoke(checkout, "aws-up", world, "\n", REPLACE_KEY="1")

    assert result.returncode == 0, result.stdout + result.stderr
    environment = (checkout / "deploy-env").read_text()
    assert "GROUNDLINE_KEY_ON_FD3=yes" in environment
    assert "GROUNDLINE_KEY_OVERWRITE=yes" in environment
    assert record(checkout)["decisions"]["anthropic_key"]["value"] == "replaced"


def test_a_rollback_applies_its_plan_without_asking(checkout: Path):
    lasting(checkout)
    world = aws_fakes.new_world(plan=CREATE_SERVER)

    # No input: a question would fail for want of an answer.
    result, world = invoke(checkout, "aws-deploy", world, GROUNDLINE_PREAPPROVED="yes")

    # The fake's server has no outputs after it's created, so the run stops
    # after the apply; what matters is that it applied without asking.
    assert "The plan you approved said it would do this if the upgrade failed" in (
        aws_fakes.flat(result.stdout)
    )
    assert any("apply" in call for call in world["calls"])


# --- A disposable deployment whose time ran out ---


def test_an_expired_disposable_deployment_locks_project_name_and_lifetime(
    checkout: Path,
):
    lasting(checkout, name="alice", lifetime="disposable")
    stub_children(checkout)

    # Its server terminated itself; Enter deploys it again.
    world = aws_fakes.new_world(
        outputs=dict(RUNNING, lifetime="disposable"),
        existing={"i-test": "terminated"},
        data_outputs={},
    )
    result, _ = invoke(checkout, "aws-up", world, "\n")

    assert result.returncode == 0, result.stdout + result.stderr
    shown = aws_fakes.flat(result.stdout)
    assert "alice's server has terminated, probably because its time limit passed." in (
        shown
    )
    assert "from your settings in infra/terraform.tfvars" in shown
    assert (
        "run make aws-destroy to remove what's left, then make aws-up to start fresh."
        in shown
    )
    assert not any(
        f"{number}) {label}" in shown
        for number in range(1, 8)
        for label in ("AWS project", "Deployment name", "Lifetime")
    )
    assert "AWS project Test project (123456789012), in eu-north-1 (locked)" in shown
    assert "Deployment name alice (locked)" in shown
    assert "Lifetime disposable:" in shown
    assert "1) Email alerts to" in shown
    assert (checkout / "aws-deploy-called").exists()


# --- One approval for a first deploy ---

CREATE_DATA: dict[str, Any] = {
    "variables": {},
    "resource_changes": [
        {
            "mode": "managed",
            "type": kind,
            "change": {"actions": ["create"], "after": {"size": 5}},
        }
        for kind in ("aws_ebs_volume", "aws_eip")
    ],
}


def first_deploy_world(server_plan: dict[str, Any]) -> dict[str, Any]:
    """Nothing exists yet: the data plan creates the volume and address, and
    applying each plan adds its outputs."""
    return aws_fakes.new_world(
        data_outputs={},
        data_plan=CREATE_DATA,
        data_pending_outputs=dict(aws_fakes.DATA_OUTPUTS),
        plan=server_plan,
        pending_outputs={"instance_id": "i-new", "auto_terminate_hours": "8"},
    )


def applies(world: dict[str, Any]) -> list[str]:
    """The folders applied, in order, as their -chdir= arguments."""
    return [c[1] for c in world["calls"] if c[0] == "terraform" and "apply" in c]


@pytest.mark.parametrize(
    "state", ["first run", "none", "kept-data", "expired-disposable"]
)
def test_canceling_aws_ups_plan_restores_the_previous_settings(
    checkout: Path, state: str
):
    tfvars = checkout / "infra/terraform.tfvars"
    if state != "first run":
        lasting(
            checkout,
            lifetime="disposable" if state == "expired-disposable" else "lasting",
        )
    original = tfvars.read_bytes() if tfvars.exists() else None
    world = first_deploy_world(CREATE_SERVER)
    if state == "kept-data":
        world = aws_fakes.new_world(plan=CREATE_SERVER)
    elif state == "expired-disposable":
        world = aws_fakes.new_world(
            plan=CREATE_SERVER,
            outputs=dict(RUNNING, lifetime="disposable"),
            existing={"i-test": "terminated"},
        )
    # Change the budget, accept the summary, then decline the plan.
    budget_row = 2 if state == "kept-data" or state == "expired-disposable" else 5

    result, world = invoke(checkout, "aws-up", world, f"{budget_row}\n50\n\n3\n")

    assert result.returncode == 1, result.stdout + result.stderr
    assert "Making these changes will:" in result.stdout
    assert not applies(world)
    assert (tfvars.read_bytes() if tfvars.exists() else None) == original
    run = record(checkout)
    assert run["decisions"]["budget_amount"]["value"] == "50"
    assert run["outcome"] == "canceled"
    assert run["plan"]["approved"] is False


def test_a_first_deploy_asks_once(checkout: Path):
    settings(checkout, "restricted")

    # One answer only: a second question would fail for want of one.
    result, world = invoke(
        checkout, "aws-deploy", first_deploy_world(CREATE_SERVER), "1\n"
    )

    assert result.returncode == 0, result.stdout + result.stderr
    shown = aws_fakes.flat(result.stdout)
    assert (
        "then create your server, running aaaaaaa, for about $0.024 an hour." in shown
    )
    assert (
        "You approved this above, and it only creates things, so it goes ahead "
        "without asking again."
    ) in shown
    assert applies(world) == ["-chdir=infra/data", "-chdir=infra"]


SERVER_PLAN_NEXT = (
    "The server's own plan is made once these exist, and goes ahead without "
    "asking if it only creates things."
)


@pytest.mark.parametrize("full_plan", ["", "1"], ids=["short", "full"])
def test_a_first_deploys_plan_says_the_servers_plan_comes_next(
    checkout: Path, full_plan: str
):
    settings(checkout, "restricted")

    # Show the plan, then make the changes.
    result, world = invoke(
        checkout,
        "aws-deploy",
        first_deploy_world(CREATE_SERVER),
        "2\n1\n",
        FULL_PLAN=full_plan,
    )

    assert result.returncode == 0, result.stdout + result.stderr
    shown = aws_fakes.flat(result.stdout)
    # The menu says how to see all of the plan, or that it shows all of it.
    if full_plan:
        assert "2) Show Terraform's whole plan first" in shown
        assert "(the full Terraform plan)" in shown
    else:
        assert (
            "2) Show Terraform's plan first (short; FULL_PLAN=1 shows all of it)"
        ) in shown
        assert "Plan: 1 to add, 0 to change, 1 to destroy." in shown
    # Only the data volume and address are in this plan: the server's comes next.
    assert shown.count(SERVER_PLAN_NEXT) == 1
    assert applies(world) == ["-chdir=infra/data", "-chdir=infra"]


def test_a_plan_with_nothing_after_it_doesnt_say_a_server_plan_comes_next(
    checkout: Path,
):
    settings(checkout, "restricted")
    world = aws_fakes.new_world(
        data_plan=CREATE_DATA,
        outputs={"instance_id": "i-test", "auto_terminate_hours": "8"},
        existing={"i-test": "running"},
    )

    # Show the plan, make the changes, then approve the in-place upgrade.
    result, world = invoke(checkout, "aws-deploy", world, "2\n1\n1\n")

    assert result.returncode == 0, result.stdout + result.stderr
    assert "Terraform's plan, short version" in result.stdout
    assert "The server's own plan" not in result.stdout
    # The data plan's question didn't cover the upgrade, so it was asked too.
    shown = aws_fakes.flat(result.stdout)
    assert shown.count("Making these changes will:") == 2
    assert "in place to aaaaaaa" in shown.split("Making these changes will:")[2]
    assert len(upgrades(world)) == 1


REPLACE_SG: dict[str, Any] = {
    "variables": {},
    "resource_changes": [
        {
            "mode": "managed",
            "type": "aws_security_group",
            "change": {"actions": ["delete", "create"], "before": {"id": "sg-1"}},
        }
    ],
}


@pytest.mark.parametrize(
    "world, absent",
    [
        # A server plan that replaces something wasn't what the first question
        # promised.
        (first_deploy_world(REPLACE_SG), "goes ahead without asking again"),
        # With a server running, the data plan's question says nothing about
        # the server.
        (
            aws_fakes.new_world(
                data_plan=CREATE_DATA,
                plan=CREATE_SERVER,
                outputs={"instance_id": "i-test", "auto_terminate_hours": "8"},
                existing={"i-test": "running"},
            ),
            "then create your server",
        ),
    ],
    ids=["replaces something", "running server"],
)
def test_the_server_plan_still_asks(checkout: Path, world: dict[str, Any], absent: str):
    settings(checkout, "restricted")

    # One answer only: the server's question fails for want of a second.
    result, world = invoke(checkout, "aws-deploy", world, "1\n")

    assert result.returncode != 0
    assert absent not in result.stdout
    assert applies(world) == ["-chdir=infra/data"]


# --- One approval when Terraform has nothing to change ---

UPGRADE_LINE = (
    "upgrade staging's server (i-test) in place to aaaaaaa. It keeps its data and "
    "address; the app is down for a minute or two."
)
KEY_LINE = "store your new Anthropic API key."


def upgrades(world: dict[str, Any]) -> list[str]:
    """The in-place upgrades sent to the server."""
    return [
        c["script"] for c in world["commands"] if "infra/server/apply" in c["script"]
    ]


def on_new(**fields: Any) -> dict[str, Any]:
    """A lasting deployment that Terraform records as running NEW, the commit
    aws-deploy deploys, so its plans are empty."""
    return running_world(
        outputs=dict(running_world()["outputs"], git_ref=NEW), **fields
    )


def test_a_new_key_with_nothing_for_terraform_to_change_is_asked_about(
    checkout: Path,
):
    lasting(checkout)

    # No answer: it has to ask before storing the key or upgrading.
    result, world = deploy_with_key(
        checkout, on_new(), "", GROUNDLINE_KEY_OVERWRITE="yes"
    )

    assert result.returncode == 1, result.stdout + result.stderr
    shown = aws_fakes.flat(result.stdout)
    assert f"Making these changes will: · {UPGRADE_LINE} · {KEY_LINE}" in shown
    assert "canceled: staging keeps running what it runs now" in result.stderr
    assert not any("put-parameter" in call for call in world["calls"])
    assert "stored_key_length" not in world
    assert not world["snapshots"]
    assert not upgrades(world)
    run = record(checkout)
    assert run["outcome"] == "canceled"
    assert run["plan"]["approved"] is False
    assert "server_changing" not in run["result"]


def test_approving_a_new_key_with_nothing_for_terraform_to_change_stores_it(
    checkout: Path,
):
    lasting(checkout)

    result, world = deploy_with_key(
        checkout, on_new(), "1\n", GROUNDLINE_KEY_OVERWRITE="yes"
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert world["stored_key_length"] == len(KEY)
    [stored] = [i for i, call in enumerate(world["calls"]) if "put-parameter" in call]
    [upgrade] = [
        i
        for i, call in enumerate(world["calls"])
        if call[1:3] == ["ssm", "send-command"] and "server/apply" in " ".join(call)
    ]
    assert stored < upgrade
    run = record(checkout)
    assert run["plan"]["approved"] is True
    assert run["plan"]["summary"] == [UPGRADE_LINE, KEY_LINE]
    assert run["result"]["snapshot"] in world["snapshots"]


@pytest.mark.parametrize(
    ("reply", "why"),
    [
        (
            f"unfinished {NEW} {OLD}\n",
            "The upgrade to aaaaaaa didn't finish, or is still running.",
        ),
        (f"finished {OLD}\n", "staging's server runs bbbbbbb."),
        # SSM can't answer: a retry still has to be able to upgrade it.
        ("", "Couldn't ask the server which commit it runs."),
    ],
    ids=["unfinished upgrade", "another finished commit", "no answer"],
)
def test_an_upgrade_with_nothing_for_terraform_to_change_is_asked_about(
    checkout: Path, reply: str, why: str
):
    lasting(checkout)
    probe: dict[str, str] = {"when": aws_fakes.COMMIT_PROBE, "stdout": reply}
    if not reply:
        probe["status"] = "Failed"

    # No answer: it has to ask before upgrading.
    result, world = invoke(checkout, "aws-deploy", on_new(ssm_replies=[probe]))

    assert result.returncode == 1, result.stdout + result.stderr
    shown = aws_fakes.flat(result.stdout)
    # Terraform's line doesn't say what comes next, since the question does.
    assert f"Terraform has nothing to change in AWS for aaaaaaa. {why}" in shown
    assert "checking live HTTPS access next" not in shown
    assert f"{why} Making these changes will: · {UPGRADE_LINE}" in shown
    assert KEY_LINE not in shown
    assert not world["snapshots"]
    assert not upgrades(world)
    run = record(checkout)
    assert run["outcome"] == "canceled"
    assert "server_changing" not in run["result"]


@pytest.mark.parametrize("lifetime", ["lasting", "disposable"])
def test_a_server_that_already_runs_the_commit_has_nothing_to_change(
    checkout: Path, lifetime: str
):
    world = on_new()
    if lifetime == "lasting":
        lasting(checkout)
    else:
        lasting(checkout, name="staging", lifetime="disposable")
        world["outputs"].update(lifetime="disposable", auto_terminate_hours="8")
        # The deadline it keeps, as the server's deadline file holds it.
        in_two_hours = int(time.time()) + 2 * 3600 + 30
        world["ssm_replies"] = [
            {"when": "terminate-at", "stdout": f"finished {NEW}\n{in_two_hours}\n"}
        ]

    # No input: a question would fail for want of an answer.
    result, world = invoke(checkout, "aws-deploy", world)

    assert result.returncode == 0, result.stdout + result.stderr
    shown = aws_fakes.flat(result.stdout)
    assert "ok: staging already runs aaaaaaa; nothing to change." in shown
    assert "Making these changes will:" not in shown
    assert not upgrades(world)
    assert not world["snapshots"]
    # Nothing changed, so a disposable server keeps its deadline.
    assert not any("terminate-at.new" in c["script"] for c in world["commands"])
    if lifetime == "disposable":
        # The deadline it kept, read from the server.
        assert "It terminates itself, with its data, at" in shown
        assert "(2 h 0 min from now)." in shown
        assert "make aws-status shows when it terminates itself." not in shown
    run = record(checkout)
    assert run["outcome"] == "succeeded"
    assert run["plan"]["approved"] is False
    assert "server_changing" not in run["result"]


RETAG_VOLUME: dict[str, Any] = {
    "variables": {},
    "resource_changes": [
        {
            "mode": "managed",
            "type": "aws_ebs_volume",
            "change": {
                "actions": ["update"],
                "before": {"id": "vol-1", "tags": {"note": "old"}},
                "after": {"id": "vol-1", "tags": {"note": "new"}},
            },
        }
    ],
}


def test_approving_only_the_data_plan_still_asks_about_the_upgrade(checkout: Path):
    lasting(checkout)
    world = running_world(
        outputs=dict(
            running_world()["outputs"],
            git_ref=NEW,
            budget_alert_email="alerts@example.com",
            budget_amount="35.00",
        ),
        data_plan=RETAG_VOLUME,
        ssm_replies=[
            {"when": aws_fakes.COMMIT_PROBE, "stdout": f"unfinished {NEW} {OLD}\n"}
        ],
    )

    # One answer, for the data plan's question: the upgrade's question has to
    # be asked too, and fails for want of a second.
    result, world = invoke(checkout, "aws-up", world, "1\n")

    assert result.returncode == 1, result.stdout + result.stderr
    shown = aws_fakes.flat(result.stdout)
    assert shown.count("Making these changes will:") == 2
    assert f"Making these changes will: · {UPGRADE_LINE}" in shown
    assert "canceled" in result.stderr
    assert applies(world) == ["-chdir=infra/data"]
    assert not upgrades(world)
    assert not world["snapshots"]


def test_a_rollback_with_nothing_for_terraform_to_change_goes_ahead(checkout: Path):
    lasting(checkout)

    # The server finished OLD; going to NEW needs no answer for a rollback.
    result, world = invoke(
        checkout, "aws-deploy", running_world(), GROUNDLINE_PREAPPROVED="yes"
    )

    assert result.returncode == 0, result.stdout + result.stderr
    shown = aws_fakes.flat(result.stdout)
    assert f"Making these changes will: · {UPGRADE_LINE}" in shown
    assert (
        "The plan you approved said it would do this if the upgrade failed, so it "
        "goes ahead without asking."
    ) in shown
    assert len(upgrades(world)) == 1
    assert record(checkout)["plan"]["approved"] is True
