"""Lasting deployments, through the actual shell scripts in a spare checkout.

A lasting deployment keeps its data, API keys, settings and address across
upgrades until someone deletes it. These check what make aws-up, aws-deploy
and aws-destroy do differently for one: the lifetime question, the folder
guard, the pre-upgrade snapshot, and teardown that keeps the data unless
DATA=delete.
"""

import json
from pathlib import Path
from typing import Any

import pytest

from tests import aws_fakes
from tests.test_aws_access_modes import UPGRADE, checkout, invoke, stub_children

__all__ = ["checkout"]  # the fixture, which pytest finds by its name here

ACCOUNT = "123456789012"
RUNNING = {"instance_id": "i-test", "auto_terminate_hours": "0", "lifetime": "lasting"}


def lasting(checkout: Path, name: str = "staging", lifetime: str = "lasting"):
    """infra/terraform.tfvars as make aws-up writes it for a lasting deployment."""
    text = (
        f'deployment_name = "{name}"\n'
        'budget_alert_email = "alerts@example.com"\n'
        'access_mode = "unrestricted"\n'
        f'lifetime = "{lifetime}"\n'
    )
    if lifetime == "lasting":
        text += 'auto_terminate_hours = "0"\nbudget_amount = "35"\n'
    (checkout / "infra/terraform.tfvars").write_text(text)


def held(checkout: Path, name: str, lifetime: str, account: str = ACCOUNT):
    """infra/data/ state in this folder for deployment NAME, in ACCOUNT."""
    state = checkout / "infra/data/terraform.tfstate.d" / account / "terraform.tfstate"
    state.parent.mkdir(parents=True, exist_ok=True)
    outputs = {
        "volume_id": aws_fakes.DATA_OUTPUTS["volume_id"],
        "deployment_name": name,
        "lifetime": lifetime,
    }
    state.write_text(
        json.dumps({"outputs": {key: {"value": v} for key, v in outputs.items()}})
    )


def calls(world: dict[str, Any], *command: str) -> list[list[str]]:
    return [
        call for call in world["calls"] if call[1 : 1 + len(command)] == list(command)
    ]


# --- Choosing a lasting deployment ---


def test_the_wizard_saves_a_lasting_deployment_with_no_time_limit(checkout: Path):
    stub_children(checkout)
    # On main, the guess is lasting. Name staging, Enter keeps the rest, and no
    # Anthropic API key to paste.
    answers = "2\nstaging\n\n\n"
    world = aws_fakes.new_world(parameter_exists=False)

    result, _ = invoke(checkout, "aws-up", world, answers)

    assert result.returncode == 0, result.stdout + result.stderr
    saved = (checkout / "infra/terraform.tfvars").read_text()
    assert 'lifetime = "lasting"' in saved
    assert 'auto_terminate_hours = "0"' in saved
    assert 'budget_amount = "35"' in saved
    # Callers from anywhere need to reach a lasting deployment.
    assert 'access_mode = "unrestricted"' in saved
    assert "monthly spend limit" in result.stdout


def test_the_wizard_saves_nothing_if_stopped_after_the_lifetime(checkout: Path):
    # Change the lifetime, then no answer to the summary.
    result, _ = invoke(checkout, "aws-up", aws_fakes.new_world(), "4\n1\n")

    assert result.returncode != 0
    assert not (checkout / "infra/terraform.tfvars").exists()


def test_an_unrecognized_lifetime_stops_aws_up_and_leaves_the_file_alone(
    checkout: Path,
):
    stub_children(checkout)
    lasting(checkout, lifetime="lastng")
    tfvars = checkout / "infra/terraform.tfvars"
    before = tfvars.read_text()

    result, _ = invoke(checkout, "aws-up", aws_fakes.new_world(), "\n\n\n")

    assert result.returncode != 0
    assert "Unrecognized lifetime: lastng" in result.stderr
    assert tfvars.read_text() == before


def test_a_disposable_deployment_saves_its_time_limit_and_default_budget(
    checkout: Path,
):
    stub_children(checkout)

    # Change the lifetime to disposable; Enter keeps the rest and the key.
    result, _ = invoke(checkout, "aws-up", aws_fakes.new_world(), "4\n1\n\n\n")

    assert result.returncode == 0, result.stdout + result.stderr
    saved = (checkout / "infra/terraform.tfvars").read_text()
    assert 'lifetime = "disposable"' in saved
    assert 'access_mode = "restricted"' in saved
    assert "auto_terminate_hours" not in saved.replace("# auto_terminate_hours", "")
    assert "budget_amount" not in saved


# --- One folder, one lasting deployment ---


def test_a_folder_holding_a_lasting_deployment_refuses_another_name(checkout: Path):
    lasting(checkout, name="alice", lifetime="disposable")
    held(checkout, "staging", "lasting")

    result, world = invoke(checkout, "aws-deploy", aws_fakes.new_world())

    assert result.returncode != 0
    assert "manages the lasting deployment staging" in result.stderr
    assert "git worktree add" in result.stderr
    assert not any("plan" in call for call in world["calls"])


def test_a_folder_holding_a_lasting_deployment_refuses_another_project(checkout: Path):
    lasting(checkout)
    held(checkout, "staging", "lasting", account="999999999999")

    result, world = invoke(checkout, "aws-deploy", aws_fakes.new_world())

    assert result.returncode != 0
    assert "in account 999999999999" in aws_fakes.flat(result.stderr)
    assert not any("plan" in call for call in world["calls"])


@pytest.mark.parametrize("name", ["alice", "production"])
def test_a_disposable_deployment_cant_become_lasting(checkout: Path, name: str):
    # Under a new name too: the folder's state would keep alice's data volume
    # and only rename it.
    lasting(checkout, name=name)
    held(checkout, "alice", "disposable")

    result, world = invoke(checkout, "aws-deploy", aws_fakes.new_world())

    assert result.returncode != 0
    assert "holds the disposable deployment alice" in result.stderr
    assert "can't become lasting" in result.stderr
    assert not any("plan" in call for call in world["calls"])


def test_a_disposable_deployment_in_another_project_doesnt_block_a_lasting_one(
    checkout: Path,
):
    # Each project has its own state, so the lasting one gets a new volume.
    lasting(checkout)
    held(checkout, "alice", "disposable", account="999999999999")

    result, _ = invoke(
        checkout, "aws-deploy", aws_fakes.new_world(outputs=RUNNING), UPGRADE
    )

    assert result.returncode == 0, result.stdout + result.stderr


def test_the_folder_still_deploys_its_own_lasting_deployment(checkout: Path):
    lasting(checkout)
    held(checkout, "staging", "lasting")

    result, _ = invoke(
        checkout, "aws-deploy", aws_fakes.new_world(outputs=RUNNING), UPGRADE
    )

    assert result.returncode == 0, result.stdout + result.stderr


# --- Sharing a project ---


def test_a_lasting_deployment_warns_when_it_shares_a_project(checkout: Path):
    lasting(checkout)
    stub_children(checkout)
    world = aws_fakes.new_world(
        running=[
            {"name": "alice", "lifetime": "disposable"},
            {"name": "staging", "lifetime": "lasting"},
        ]
    )

    result, _ = invoke(checkout, "aws-up", world, "\n\n")

    assert result.returncode == 0, result.stdout + result.stderr
    assert "other deployments run in" in result.stderr and "alice" in result.stderr
    assert "best in an AWS project of its own" in result.stderr


def test_a_disposable_deployment_warns_when_a_lasting_one_shares_its_project(
    checkout: Path,
):
    lasting(checkout, name="alice", lifetime="disposable")
    stub_children(checkout)
    world = aws_fakes.new_world(running=[{"name": "staging", "lifetime": "lasting"}])

    result, _ = invoke(checkout, "aws-up", world, "\n\n")

    assert result.returncode == 0, result.stdout + result.stderr
    assert "the lasting deployment staging runs in" in result.stderr


# --- Upgrading ---


def test_an_upgrade_takes_a_snapshot_first_and_keeps_only_the_newest(checkout: Path):
    lasting(checkout)
    world = aws_fakes.new_world(
        outputs=RUNNING, snapshots=["snap-old"], newer_commit=True
    )

    result, world = invoke(checkout, "aws-deploy", world, UPGRADE)

    assert result.returncode == 0, result.stdout + result.stderr
    [created] = calls(world, "ec2", "create-snapshot")
    assert created[created.index("--volume-id") + 1] == "vol-0123456789abcdef0"
    assert world["snapshots"] == ["snap-00000000000000002"]
    assert "deleted the older snapshot snap-old" in result.stdout
    # Before the upgrade's migrations run.
    order = [" ".join(call) for call in world["calls"]]
    snapshot_at = next(i for i, c in enumerate(order) if "create-snapshot" in c)
    waited_at = next(i for i, c in enumerate(order) if "wait snapshot-completed" in c)
    deleted_at = next(i for i, c in enumerate(order) if "delete-snapshot" in c)
    upgrade_at = next(
        i for i, c in enumerate(order) if "send-command" in c and "server/apply" in c
    )
    # The older snapshot goes only once the new one is complete.
    assert snapshot_at < waited_at < deleted_at < upgrade_at
    # A lasting deployment's data volume never goes with its server.
    [marked] = calls(world, "ec2", "modify-instance-attribute")
    assert '"DeleteOnTermination":false' in " ".join(marked)


def test_a_disposable_upgrade_takes_no_snapshot(checkout: Path):
    lasting(checkout, name="alice", lifetime="disposable")
    world = aws_fakes.new_world(
        outputs={"instance_id": "i-test", "auto_terminate_hours": "8"}
    )

    result, world = invoke(checkout, "aws-deploy", world, UPGRADE)

    assert result.returncode == 0, result.stdout + result.stderr
    assert not calls(world, "ec2", "create-snapshot")


def test_a_failed_snapshot_stops_the_upgrade(checkout: Path):
    lasting(checkout)
    world = aws_fakes.new_world(
        outputs=RUNNING,
        snapshots=["snap-old"],
        newer_commit=True,
        snapshot_create_error="SnapshotLimitExceeded",
    )

    result, world = invoke(checkout, "aws-deploy", world, UPGRADE)

    assert result.returncode != 0
    assert "couldn't take a snapshot" in result.stderr
    assert world["snapshots"] == ["snap-old"]
    assert not any("server/apply" in c["script"] for c in world["commands"])


def test_a_snapshot_that_doesnt_complete_keeps_the_older_one_and_stops(
    checkout: Path,
):
    lasting(checkout)
    world = aws_fakes.new_world(
        outputs=RUNNING, snapshots=["snap-old"], newer_commit=True, snapshot_fails=True
    )

    result, world = invoke(checkout, "aws-deploy", world, UPGRADE)

    assert result.returncode != 0
    assert "didn't complete, so the server wasn't changed" in aws_fakes.flat(
        result.stderr
    )
    assert "snap-old" in world["snapshots"]
    assert not calls(world, "ec2", "delete-snapshot")
    assert not any("server/apply" in c["script"] for c in world["commands"])


def test_a_retry_upgrades_only_once_the_earlier_runs_snapshot_completes(
    checkout: Path,
):
    # The first run's snapshot is tagged aaaaaaa as soon as it's started, so a
    # retry of aaaaaaa mustn't take that tag as a sign that aaaaaaa has run.
    lasting(checkout)
    world = aws_fakes.new_world(
        outputs=RUNNING, snapshots=["snap-old"], newer_commit=True, snapshot_fails=True
    )
    result, world = invoke(checkout, "aws-deploy", world, UPGRADE)
    assert result.returncode != 0
    started = "snap-00000000000000002"
    assert world["snapshot_states"][started] == "pending"

    # The snapshot is still pending: the retry waits for it again, and stops.
    result, world = invoke(checkout, "aws-deploy", world, UPGRADE)

    assert result.returncode != 0
    assert f"Finishing the snapshot {started}" in result.stdout
    assert f"the snapshot {started} didn't complete" in result.stderr
    assert not any("server/apply" in c["script"] for c in world["commands"])

    # Once it completes, the retry upgrades.
    world["snapshot_fails"] = False
    result, world = invoke(checkout, "aws-deploy", world, UPGRADE)

    assert result.returncode == 0, result.stdout + result.stderr
    assert len(calls(world, "ec2", "create-snapshot")) == 1
    assert f"finished {started}" in result.stdout
    assert world["snapshots"] == [started]
    order = [" ".join(call) for call in world["calls"]]
    completed_at = max(i for i, c in enumerate(order) if "wait snapshot-completed" in c)
    upgrade_at = next(
        i for i, c in enumerate(order) if "send-command" in c and "server/apply" in c
    )
    assert completed_at < upgrade_at


def is_check(call: str) -> bool:
    """The check before anything changes: infra/server/deploy-lock.sh on its
    own. The upgrade's command starts with it too, then runs server/apply."""
    return "send-command" in call and "flock --wait" in call and "apply" not in call


def test_a_deploy_checks_the_server_is_free_before_changing_anything(
    checkout: Path,
):
    # An upgrade a deploy stopped watching may still be running its migrations:
    # neither Terraform nor the snapshot may start before it ends.
    lasting(checkout)
    world = aws_fakes.new_world(
        outputs=RUNNING,
        existing={"i-test": "running"},
        snapshots=["snap-old"],
        newer_commit=True,
    )

    result, world = invoke(checkout, "aws-deploy", world, UPGRADE)

    assert result.returncode == 0, result.stdout + result.stderr
    assert "no other deploy is changing it" in result.stdout
    order = [" ".join(call) for call in world["calls"]]
    checked_at = next(i for i, c in enumerate(order) if is_check(c))
    # Terraform changes nothing that it hasn't planned first.
    planned_at = next(
        i for i, c in enumerate(order) if c.startswith("terraform") and " plan " in c
    )
    snapshot_at = next(i for i, c in enumerate(order) if "create-snapshot" in c)
    upgrade_at = next(
        i for i, c in enumerate(order) if "send-command" in c and "server/apply" in c
    )
    assert checked_at < planned_at < snapshot_at < upgrade_at


def test_an_upgrade_still_running_stops_a_retry_before_anything_changes(
    checkout: Path,
):
    lasting(checkout)
    world = aws_fakes.new_world(
        outputs=RUNNING,
        existing={"i-test": "running"},
        snapshots=["snap-old"],
        newer_commit=True,
        ssm_replies=[
            {
                "when": "flock --wait",
                "status": "Failed",
                "stderr": "groundline: another deploy is still changing the server"
                " (started at 2026-12-02T10:00:00Z), so this one changed nothing.",
            }
        ],
    )

    result, world = invoke(checkout, "aws-deploy", world)

    assert result.returncode != 0
    shown = aws_fakes.flat(result.stderr)
    assert "another deploy is still changing the server" in shown
    assert "so nothing was changed" in shown
    assert not any(call[0] == "terraform" and "plan" in call for call in world["calls"])
    assert not calls(world, "ec2", "create-snapshot")
    assert world["snapshots"] == ["snap-old"]
    assert not any("server/apply" in c["script"] for c in world["commands"])


@pytest.mark.parametrize("state", ["stopped", "terminated"])
def test_a_server_that_isnt_running_isnt_checked(checkout: Path, state: str):
    lasting(checkout)
    world = aws_fakes.new_world(outputs=RUNNING, existing={"i-test": state})

    result, world = invoke(checkout, "aws-deploy", world, UPGRADE)

    # A stopped server stops the deploy before anything changes; a terminated
    # one gets a new server.
    if state == "stopped":
        assert result.returncode == 1, result.stdout + result.stderr
        assert "staging's server (i-test) is stopped" in result.stderr
    else:
        assert result.returncode == 0, result.stdout + result.stderr
    assert not any(is_check(" ".join(call)) for call in world["calls"])


def test_a_snapshot_that_completes_after_its_run_stopped_is_the_only_one_kept(
    checkout: Path,
):
    # The first run stops waiting for its snapshot, which AWS then finishes: a
    # retry keeps that one, and the older one goes, as after any upgrade.
    lasting(checkout)
    world = aws_fakes.new_world(
        outputs=RUNNING, snapshots=["snap-old"], newer_commit=True, snapshot_fails=True
    )
    result, world = invoke(checkout, "aws-deploy", world, UPGRADE)
    assert result.returncode != 0
    started = "snap-00000000000000002"
    world["snapshot_states"][started] = "completed"
    world["snapshot_fails"] = False

    result, world = invoke(checkout, "aws-deploy", world, UPGRADE)

    assert result.returncode == 0, result.stdout + result.stderr
    shown = aws_fakes.flat(result.stdout)
    assert f"kept {started}, which holds the data from before aaaaaaa" in shown
    assert "deleted the older snapshot snap-old" in shown
    assert world["snapshots"] == [started]
    assert len(calls(world, "ec2", "create-snapshot")) == 1
    assert any("server/apply" in c["script"] for c in world["commands"])


@pytest.mark.parametrize("kind", ["same", "older"])
def test_a_snapshot_that_cant_be_deleted_when_one_is_kept_is_reported(
    checkout: Path, kind: str
):
    # A completed one changes no later plan, so the upgrade goes ahead.
    lasting(checkout)
    kept = {"same": "aaaaaaa", "older": "bbbbbbb"}[kind]
    world = aws_fakes.new_world(
        outputs=RUNNING,
        snapshots=["snap-older", "snap-kept"],
        snapshot_commits={"snap-older": "ccccccc", "snap-kept": kept},
        snapshot_delete_errors=["snap-older"],
    )

    result, world = invoke(checkout, "aws-deploy", world, UPGRADE)

    assert result.returncode == 0, result.stdout + result.stderr
    assert "couldn't delete the older snapshot snap-older" in result.stderr
    assert world["snapshots"] == ["snap-older", "snap-kept"]
    assert any("server/apply" in c["script"] for c in world["commands"])


@pytest.mark.parametrize(
    "snapshots", [["snap-old", "snap-bad"], ["snap-bad"]], ids=["older", "only"]
)
def test_a_snapshot_that_failed_is_taken_again(checkout: Path, snapshots: list[str]):
    # snap-bad was started before upgrading to aaaaaaa, the commit deployed
    # here, and failed, so that run stopped before aaaaaaa ran.
    lasting(checkout)
    world = aws_fakes.new_world(
        outputs=RUNNING,
        snapshots=list(snapshots),
        snapshot_commits={"snap-bad": "aaaaaaa"},
        snapshot_states={"snap-bad": "error"},
        newer_commit=True,
    )

    result, world = invoke(checkout, "aws-deploy", world, UPGRADE)

    assert result.returncode == 0, result.stdout + result.stderr
    assert len(calls(world, "ec2", "create-snapshot")) == 1
    new = f"snap-{len(snapshots) + 1:017d}"
    assert world["snapshots"] == [new]
    assert "deleted the older snapshot snap-bad" in result.stdout
    assert any("server/apply" in c["script"] for c in world["commands"])


@pytest.mark.parametrize("state", ["pending", "error"])
def test_a_run_that_keeps_the_snapshot_deletes_an_unfinished_one(
    checkout: Path, state: str
):
    # snap-left, from a stopped upgrade to ccccccc, would otherwise complete
    # later and pass for the newest snapshot: a deploy of ccccccc would take none.
    lasting(checkout)
    world = aws_fakes.new_world(
        outputs=RUNNING,
        snapshots=["snap-old", "snap-left"],
        snapshot_commits={"snap-old": "aaaaaaa", "snap-left": "ccccccc"},
        snapshot_states={"snap-left": state},
    )

    result, world = invoke(checkout, "aws-deploy", world, UPGRADE)

    assert result.returncode == 0, result.stdout + result.stderr
    assert not calls(world, "ec2", "create-snapshot")
    shown = aws_fakes.flat(result.stdout)
    assert "kept snap-old, which holds the data from before aaaaaaa" in shown
    assert "deleted snap-left, an unfinished snapshot an earlier run left" in shown
    assert world["snapshots"] == ["snap-old"]
    assert any("server/apply" in c["script"] for c in world["commands"])


def test_an_unfinished_snapshot_that_cant_be_deleted_stops_the_upgrade(
    checkout: Path,
):
    lasting(checkout)
    world = aws_fakes.new_world(
        outputs=RUNNING,
        snapshots=["snap-old", "snap-left"],
        snapshot_commits={"snap-old": "aaaaaaa", "snap-left": "ccccccc"},
        snapshot_states={"snap-left": "pending"},
        snapshot_delete_errors=["snap-left"],
    )

    result, world = invoke(checkout, "aws-deploy", world, UPGRADE)

    assert result.returncode != 0
    assert "couldn't delete snap-left" in result.stderr
    assert "so the server wasn't changed" in result.stderr
    assert not any("server/apply" in c["script"] for c in world["commands"])


def replacing_the_server() -> dict[str, Any]:
    """A plan that replaces the server, as an edit to its startup script does."""
    return {
        "variables": {},
        "resource_changes": [
            {
                "mode": "managed",
                "type": "aws_instance",
                "change": {
                    "actions": ["delete", "create"],
                    "before": {"id": "i-test"},
                    "after": {},
                },
            }
        ],
    }


def server_applied_at(world: dict[str, Any]) -> int:
    """Where in the calls Terraform made the server's changes."""
    return next(
        i
        for i, call in enumerate(world["calls"])
        if call[0] == "terraform"
        and "apply" in call
        and not any(arg.endswith("infra/data") for arg in call)
    )


@pytest.mark.parametrize(
    ("outputs", "plan"),
    [
        # A new server, which migrates the data as it starts.
        (RUNNING, replacing_the_server()),
        # make aws-destroy kept the data; a new server starts on it.
        ({}, replacing_the_server()),
    ],
    ids=["replaced", "after-destroy"],
)
def test_a_new_server_on_kept_data_gets_a_snapshot_before_terraform_makes_it(
    checkout: Path, outputs: dict[str, str], plan: dict[str, Any]
):
    lasting(checkout)
    world = aws_fakes.new_world(
        outputs=dict(outputs),
        plan=plan,
        pending_outputs={"instance_id": "i-new", "auto_terminate_hours": "0"},
        snapshots=["snap-old"],
        newer_commit=True,
    )

    result, world = invoke(checkout, "aws-deploy", world, "1\n")

    assert result.returncode == 0, result.stdout + result.stderr
    [created] = calls(world, "ec2", "create-snapshot")
    assert world["calls"].index(created) < server_applied_at(world)
    assert world["snapshots"] == ["snap-00000000000000002"]
    assert not any("server/apply" in c["script"] for c in world["commands"])


def test_canceling_the_server_plan_takes_no_snapshot(checkout: Path):
    lasting(checkout)
    world = aws_fakes.new_world(
        outputs=RUNNING,
        plan=replacing_the_server(),
        snapshots=["snap-old"],
        newer_commit=True,
    )

    result, world = invoke(checkout, "aws-deploy", world, "3\n")

    assert result.returncode != 0
    assert not calls(world, "ec2", "create-snapshot")
    assert world["snapshots"] == ["snap-old"]


def test_a_new_lasting_deployment_takes_no_snapshot(checkout: Path):
    # Its data volume is made by this run, so it holds nothing yet.
    lasting(checkout)
    world = aws_fakes.new_world(
        data_outputs={},
        data_pending_outputs=dict(aws_fakes.DATA_OUTPUTS),
        data_plan={
            "variables": {},
            "resource_changes": [
                {
                    "mode": "managed",
                    "type": "aws_ebs_volume",
                    "change": {"actions": ["create"], "before": None},
                }
            ],
        },
        plan=replacing_the_server(),
        pending_outputs={"instance_id": "i-new", "auto_terminate_hours": "0"},
    )

    result, world = invoke(checkout, "aws-deploy", world, "1\n1\n")

    assert result.returncode == 0, result.stdout + result.stderr
    assert not calls(world, "ec2", "create-snapshot")


def test_kept_data_with_no_snapshot_yet_gets_one(checkout: Path):
    # Data from an earlier run, even if this commit has already run on it,
    # with no snapshot to restore.
    lasting(checkout)
    world = aws_fakes.new_world(outputs=RUNNING)

    result, world = invoke(checkout, "aws-deploy", world, UPGRADE)

    assert result.returncode == 0, result.stdout + result.stderr
    assert world["snapshots"] == ["snap-00000000000000001"]


@pytest.mark.parametrize(
    ("snapshot_commit", "said"),
    [
        # A settings change or a retry; or, after rolling back from aaaaaaa,
        # going forward to it again: the snapshot from before aaaaaaa is the
        # one to restore, whatever commit the server runs now.
        (
            "aaaaaaa",
            "no new snapshot: kept snap-old, which holds the data from before aaaaaaa.",
        ),
        # A rollback: the fake git says aaaaaaa is older than bbbbbbb.
        (
            "bbbbbbb",
            "no new snapshot: aaaaaaa is older than bbbbbbb, which has already run "
            "on this data. Kept snap-old, taken before upgrading to bbbbbbb; "
            "restoring it brings back the data from before bbbbbbb.",
        ),
    ],
    ids=["same", "older"],
)
def test_a_run_that_doesnt_move_past_the_snapshot_keeps_it(
    checkout: Path, snapshot_commit: str, said: str
):
    lasting(checkout)
    world = aws_fakes.new_world(
        outputs=RUNNING,
        snapshots=["snap-old"],
        snapshot_commits={"snap-old": snapshot_commit},
    )

    result, world = invoke(checkout, "aws-deploy", world, UPGRADE)

    assert result.returncode == 0, result.stdout + result.stderr
    assert not calls(world, "ec2", "create-snapshot")
    assert world["snapshots"] == ["snap-old"]
    assert said in aws_fakes.flat(result.stdout)
    assert any("server/apply" in c["script"] for c in world["commands"])


@pytest.mark.parametrize(
    ("snapshot_commit", "newer", "recorded"),
    [
        ("bbbbbbb", True, "snap-00000000000000002"),
        ("aaaaaaa", False, "snap-old"),
        ("bbbbbbb", False, "snap-old"),
    ],
    ids=["taken", "same", "older"],
)
def test_the_run_record_keeps_the_snapshot_to_restore(
    checkout: Path, snapshot_commit: str, newer: bool, recorded: str
):
    lasting(checkout)
    world = aws_fakes.new_world(
        outputs=RUNNING,
        snapshots=["snap-old"],
        snapshot_commits={"snap-old": snapshot_commit},
        newer_commit=newer,
    )

    result, world = invoke(checkout, "aws-deploy", world, UPGRADE)

    assert result.returncode == 0, result.stdout + result.stderr
    [path] = (checkout / "infra" / "runs").glob("*.json")
    assert json.loads(path.read_text())["result"]["snapshot"] == recorded


def test_a_snapshot_lookup_that_fails_changes_nothing(checkout: Path):
    # Without it, there's no telling whether the data needs a snapshot first.
    lasting(checkout)
    world = aws_fakes.new_world(outputs=RUNNING, snapshot_lookup_error="AccessDenied")

    result, world = invoke(checkout, "aws-deploy", world)

    assert result.returncode != 0
    assert "couldn't check staging's pre-upgrade snapshots" in aws_fakes.flat(
        result.stderr
    )
    assert ["terraform", "-chdir=infra", "plan"] not in [c[:3] for c in world["calls"]]
    assert not any("server/apply" in c["script"] for c in world["commands"])


@pytest.mark.parametrize(
    ("running", "snapshot_commit", "newer", "answer", "says"),
    [
        (
            "a" * 40,
            None,
            False,
            "",
            ["Already up to date: staging runs the latest main, aaaaaaa"],
        ),
        (
            "b" * 40,
            "bbbbbbb",
            False,
            "",
            [
                "aaaaaaa is an older commit.",
                "aaaaaaa is older than bbbbbbb, which has already run on its data, so "
                "it keeps the snapshot from before bbbbbbb, snap-old, for restoring. "
                "It won't go back automatically if the check fails.",
            ],
        ),
        (
            "b" * 40,
            "bbbbbbb",
            True,
            "",
            [
                "It takes a snapshot of its data first; if that fails, the server "
                "isn't changed. If the check fails afterwards, it goes back to bbbbbbb "
                "automatically.",
            ],
        ),
        # Going forward again after rolling back from aaaaaaa: the snapshot from
        # before aaaaaaa is still the way back.
        (
            "b" * 40,
            "aaaaaaa",
            True,
            "",
            [
                "It takes no new snapshot: it keeps snap-old, which holds its data "
                "from before aaaaaaa. If the check fails afterwards, it goes back to "
                "bbbbbbb automatically.",
            ],
        ),
        # make aws-destroy kept the data; Enter keeps the settings.
        (
            None,
            "aaaaaaa",
            False,
            "\n",
            [
                "This creates a new server for staging and reattaches its kept data "
                "and address.",
                "It takes no new snapshot: it keeps snap-old, which holds its data "
                "from before aaaaaaa.",
            ],
        ),
    ],
    ids=["up to date", "rollback", "upgrade", "retry", "after-destroy"],
)
def test_aws_up_says_whether_an_upgrade_takes_a_snapshot(
    checkout: Path,
    running: str | None,
    snapshot_commit: str | None,
    newer: bool,
    answer: str,
    says: list[str],
):
    lasting(checkout)
    stub_children(checkout)
    fields: dict[str, Any] = {"newer_commit": newer}
    if running:
        fields["outputs"] = dict(
            RUNNING,
            git_ref=running,
            repository_url="https://example.com/repo.git",
            access_mode="unrestricted",
        )
        fields["existing"] = {"i-test": "running"}
    if snapshot_commit:
        fields["snapshots"] = ["snap-old"]
        fields["snapshot_commits"] = {"snap-old": snapshot_commit}
    world = aws_fakes.new_world(**fields)

    result, _ = invoke(checkout, "aws-up", world, answer)

    assert result.returncode == 0, result.stdout + result.stderr
    shown = aws_fakes.flat(result.stdout)
    for said in says:
        assert said in shown


def test_aws_up_says_when_it_finishes_an_earlier_runs_snapshot(checkout: Path):
    lasting(checkout)
    stub_children(checkout)
    world = aws_fakes.new_world(
        outputs=dict(
            RUNNING,
            git_ref="b" * 40,
            repository_url="https://example.com/repo.git",
            access_mode="unrestricted",
        ),
        existing={"i-test": "running"},
        newer_commit=True,
        snapshots=["snap-old", "snap-half"],
        snapshot_commits={"snap-old": "bbbbbbb", "snap-half": "aaaaaaa"},
        snapshot_states={"snap-half": "pending"},
    )

    result, _ = invoke(checkout, "aws-up", world)

    assert result.returncode == 0, result.stdout + result.stderr
    assert (
        "It first finishes the snapshot of its data an earlier deploy started, "
        "snap-half; if that fails, the server isn't changed."
    ) in aws_fakes.flat(result.stdout)


def upgrade_to(checkout: Path, commit: str) -> str:
    """A script that runs make aws-upgrade TO=COMMIT, for invoke."""
    wrapper = checkout / "scripts" / "upgrade-to"
    wrapper.write_text(f'#!/bin/sh\nexec "$(dirname "$0")/aws-upgrade" --to {commit}\n')
    wrapper.chmod(0o755)
    return wrapper.name


def test_running_again_on_a_branch_keeps_a_lasting_deployment_on_main(checkout: Path):
    lasting(checkout)
    stub_children(checkout)
    world = aws_fakes.new_world(
        branch="fix-thing",
        outputs=dict(RUNNING, git_ref="b" * 40, access_mode="unrestricted"),
        existing={"i-test": "running"},
        newer_commit=True,
    )

    result, _ = invoke(checkout, "aws-up", world)

    assert result.returncode == 0, result.stdout + result.stderr
    assert "upgrading staging in Test project (123456789012) to aaaaaaa (main)" in (
        aws_fakes.flat(result.stdout)
    )
    assert "fix-thing" not in result.stdout


@pytest.mark.parametrize(("typed", "deployed"), [("stagin", False), ("staging", True)])
def test_a_branch_goes_to_a_lasting_deployment_only_once_its_name_is_typed(
    checkout: Path, typed: str, deployed: bool
):
    lasting(checkout)
    stub_children(checkout)
    # newer_commit: main doesn't have it.
    world = aws_fakes.new_world(
        outputs=dict(RUNNING, git_ref="b" * 40, access_mode="unrestricted"),
        existing={"i-test": "running"},
        newer_commit=True,
    )

    result, _ = invoke(checkout, upgrade_to(checkout, "fix-thing"), world, f"{typed}\n")

    assert (result.returncode == 0) == deployed, result.stdout + result.stderr
    assert (
        "Callers rely on the lasting deployment staging. Deploying fix-thing puts code "
        "that isn't merged into main in front of them."
    ) in aws_fakes.flat(result.stdout)
    assert (checkout / "aws-deploy-called").exists() == deployed
    if not deployed:
        assert "canceled: staging keeps running what it runs now" in result.stderr


def test_upgrading_needs_a_running_server(checkout: Path):
    lasting(checkout)
    stub_children(checkout)

    # make aws-destroy kept the data; no server runs.
    result, _ = invoke(
        checkout, upgrade_to(checkout, "fix-thing"), aws_fakes.new_world()
    )

    assert result.returncode != 0
    assert (
        "staging has no server in Test project (123456789012) to upgrade: run make "
        "aws-up to deploy it"
    ) in aws_fakes.flat(result.stderr)
    assert not (checkout / "aws-deploy-called").exists()


@pytest.mark.parametrize(
    ("lifetime", "says"),
    [
        (
            "lasting",
            "make aws-destroy keeps it; make aws-destroy DATA=delete deletes it.",
        ),
        ("disposable", "make aws-destroy deletes it."),
    ],
)
def test_the_stored_key_says_what_destroy_does_with_it(
    checkout: Path, lifetime: str, says: str
):
    lasting(
        checkout,
        name="alice" if lifetime == "disposable" else "staging",
        lifetime=lifetime,
    )
    stub_children(checkout)
    world = aws_fakes.new_world()

    result, _ = invoke(checkout, "aws-up", world, "\n\n\n\n")

    assert says in aws_fakes.flat(result.stdout), result.stdout + result.stderr
    if lifetime == "lasting":
        assert "make aws-destroy deletes it." not in result.stdout


def test_what_next_says_destroy_keeps_a_lasting_deployments_data(checkout: Path):
    lasting(checkout)
    world = aws_fakes.new_world(
        outputs={**RUNNING, "app_url": "https://1.1.1.1", "access_mode": "unrestricted"}
    )

    result, _ = invoke(checkout, "aws-deploy", world, UPGRADE)

    assert result.returncode == 0, result.stdout + result.stderr
    assert "It's a lasting deployment, so it has no time limit" in aws_fakes.flat(
        result.stdout
    )
    assert "make aws-destroy DATA=delete deletes those too" in result.stdout
    assert "$4.05 a month" in result.stdout


def test_the_kept_data_cost_follows_the_volume_size(checkout: Path):
    lasting(checkout)
    world = aws_fakes.new_world(
        outputs={
            **RUNNING,
            "app_url": "https://1.1.1.1",
            "access_mode": "unrestricted",
        },
        data_outputs={**aws_fakes.DATA_OUTPUTS, "data_volume_gib": "20"},
        server_commit="a" * 40,
    )

    result, _ = invoke(checkout, "aws-deploy", world, UPGRADE)

    assert result.returncode == 0, result.stdout + result.stderr
    assert "$5.25 a month; make aws-destroy DATA=delete" in result.stdout

    world = aws_fakes.new_world(
        outputs=DESTROYABLE,
        data_outputs={**aws_fakes.DATA_OUTPUTS, "data_volume_gib": "20"},
        existing={"i-test": "terminated"},
    )
    result, _ = destroy(checkout, world, "1\n")

    assert result.returncode == 0, result.stdout + result.stderr
    assert "(vol-0123456789abcdef0, 20 GiB)" in result.stdout
    assert "about $5.25 a month" in result.stdout


# --- Tearing down ---

DESTROYABLE = {
    "instance_id": "i-test",
    "security_group_id": "sg-test",
    "iam_role_name": "groundline-instance-staging",
    "instance_profile_name": "groundline-instance-staging",
    "budget_name": "groundline-monthly-staging",
    "anthropic_parameter_name": "/groundline/staging/anthropic-api-key",
    "lifetime": "lasting",
}


def destroy(checkout: Path, world: dict[str, Any], answer: str, *args: str):
    script = checkout / "scripts" / "aws-destroy-with-args"
    script.write_text(
        f'#!/bin/sh\nexec "{checkout}/scripts/aws-destroy" {" ".join(args)}\n'
    )
    script.chmod(0o755)
    return invoke(checkout, script.name, world, answer)


def test_destroy_keeps_a_lasting_deployments_data_address_and_key(checkout: Path):
    lasting(checkout)
    world = aws_fakes.new_world(
        outputs=DESTROYABLE, existing={"i-test": "terminated"}, snapshots=["snap-1"]
    )

    result, world = destroy(checkout, world, "1\n")

    assert result.returncode == 0, result.stdout + result.stderr
    assert world["destroyed"] and not world["data_destroyed"]
    assert world["parameter_exists"]
    assert world["snapshots"] == ["snap-1"]
    assert "kept its data" in result.stdout
    assert "about $4.05 a month" in result.stdout
    assert "make aws-destroy DATA=delete" in result.stdout
    assert not any(
        c[0] == "terraform" and "-chdir=infra/data" in c and "plan" in c
        for c in world["calls"]
    )


def test_destroy_initialises_both_roots_before_planning(checkout: Path):
    # A checkout that has never deployed from this version has no
    # infra/data/.terraform, so destroying has to initialise it.
    lasting(checkout, lifetime="disposable")
    world = aws_fakes.new_world(
        outputs=dict(DESTROYABLE, lifetime="disposable"),
        existing={"i-test": "terminated"},
    )

    result, world = destroy(checkout, world, "1\n")

    assert result.returncode == 0, result.stdout + result.stderr
    terraform = [c for c in world["calls"] if c[0] == "terraform"]
    first_plan = next(i for i, c in enumerate(terraform) if "plan" in c)
    inits = [c for c in terraform[:first_plan] if "init" in c]
    assert {next(a for a in c if a.startswith("-chdir=")) for c in inits} == {
        "-chdir=infra",
        "-chdir=infra/data",
    }


def test_destroy_deletes_a_server_made_before_data_volumes(checkout: Path):
    lasting(checkout, lifetime="disposable")
    world = aws_fakes.new_world(
        outputs=dict(DESTROYABLE, lifetime="disposable"),
        data_outputs={},
        existing={"i-test": "terminated"},
    )

    result, world = destroy(checkout, world, "1\n")

    assert result.returncode == 0, result.stdout + result.stderr
    assert world["destroyed"]
    assert "your deployment is deleted" in result.stdout


def test_data_delete_needs_the_name_typed_exactly(checkout: Path):
    lasting(checkout)
    world = aws_fakes.new_world(outputs=DESTROYABLE, existing={"i-test": "terminated"})

    result, world = destroy(checkout, world, "stagin\n", "--data", "delete")

    assert result.returncode != 0
    assert "canceled: staging and its data are unchanged." in (
        aws_fakes.flat(result.stderr)
    )
    assert not world["destroyed"] and not world["data_destroyed"]
    assert world["parameter_exists"]


def test_canceling_destroy_of_a_running_server_says_it_keeps_running(checkout: Path):
    lasting(checkout)
    world = aws_fakes.new_world(outputs=DESTROYABLE, existing={"i-test": "running"})

    result, world = destroy(checkout, world, "3\n")

    assert result.returncode != 0
    assert "canceled: staging keeps running, with its data." in aws_fakes.flat(
        result.stderr
    )
    assert not world["destroyed"]


@pytest.mark.parametrize(
    ("answer", "says"),
    [
        ("1\n", "ok: deleted the server of staging and kept its data."),
        ("3\n", "canceled: staging keeps its stopped server and its data."),
    ],
    ids=["approved", "canceled"],
)
def test_destroy_deletes_a_stopped_server(checkout: Path, answer: str, says: str):
    lasting(checkout)
    world = aws_fakes.new_world(
        outputs=DESTROYABLE, existing={"i-test": "stopped"}, destroy_terminates=True
    )

    result, world = destroy(checkout, world, answer)

    shown = aws_fakes.flat(result.stdout + result.stderr)
    assert says in shown, shown
    if answer == "1\n":
        assert result.returncode == 0, shown
        assert world["destroyed"] and not world["data_destroyed"]
        assert "instance i-test is terminated" in shown
    else:
        assert result.returncode != 0
        assert not world["destroyed"]


def test_data_delete_deletes_everything_once_the_name_is_typed(checkout: Path):
    lasting(checkout)
    world = aws_fakes.new_world(
        outputs=DESTROYABLE, existing={"i-test": "terminated"}, snapshots=["snap-1"]
    )

    result, world = destroy(checkout, world, "staging\n1\n", "--data", "delete")

    assert result.returncode == 0, result.stdout + result.stderr
    assert world["destroyed"] and world["data_destroyed"]
    assert world["snapshots"] == []
    assert not world["parameter_exists"]
    assert "There's no backup" in result.stdout
    # This run deleted the server, so it checks that it's gone.
    assert "instance i-test is terminated" in result.stdout
    assert "no server left to check" not in result.stdout
    # The server's Terraform finds the volume and address by the name.
    plans = [c for c in world["calls"] if c[0] == "terraform" and "plan" in c]
    assert len(plans) == 2
    assert all("deployment_name=staging" in plan for plan in plans), plans


def test_data_delete_reports_snapshots_it_couldnt_check(checkout: Path):
    # A failed lookup isn't "no snapshots": they may still be there, and cost money.
    lasting(checkout)
    world = aws_fakes.new_world(
        outputs=DESTROYABLE,
        existing={"i-test": "terminated"},
        snapshots=["snap-1"],
        snapshot_lookup_error="AccessDenied",
    )

    result, world = destroy(checkout, world, "staging\n1\n", "--data", "delete")

    assert result.returncode != 0
    assert "couldn't check for pre-upgrade snapshots of staging" in result.stderr
    assert "your deployment is deleted" not in result.stdout
    # The rest of the cleanup still ran.
    assert world["destroyed"] and world["data_destroyed"]
    assert not world["parameter_exists"]


def test_data_delete_after_keeping_the_data_reports_no_leftovers(checkout: Path):
    # make aws-destroy deleted the server and kept the data; DATA=delete now
    # finds no server outputs, and nothing of the server to check.
    lasting(checkout)
    world = aws_fakes.new_world(
        outputs={},
        data_outputs=dict(
            aws_fakes.DATA_OUTPUTS, deployment_name="staging", lifetime="lasting"
        ),
        snapshots=["snap-1"],
    )

    result, world = destroy(checkout, world, "staging\n1\n", "--data", "delete")

    assert result.returncode == 0, result.stdout + result.stderr
    assert world["data_destroyed"]
    assert world["snapshots"] == []
    assert "couldn't check" not in result.stdout + result.stderr
    assert "no server left to check" in result.stdout
    assert "data volume vol-0123456789abcdef0 is gone" in result.stdout


@pytest.mark.parametrize(
    ("leftover", "says"),
    [
        ({"instance_id": "i-test"}, "instance i-test is terminated"),
        (
            {"security_group_id": "sg-test"},
            "the server is gone: this run deleted what was left of it",
        ),
    ],
    ids=["instance", "no instance"],
)
def test_data_delete_checks_a_server_whose_outputs_an_earlier_run_removed(
    checkout: Path, leftover: dict[str, str], says: str
):
    # An earlier make aws-destroy stopped partway: the server's outputs are
    # gone, but some of it is still in Terraform's state, so this run deletes
    # it and says the server is gone, checking the instance if it has one.
    lasting(checkout)
    world = aws_fakes.new_world(
        outputs={},
        leftover_resources=leftover,
        existing={"i-test": "running"},
        destroy_terminates=True,
        data_outputs=dict(
            aws_fakes.DATA_OUTPUTS, deployment_name="staging", lifetime="lasting"
        ),
    )

    result, world = destroy(checkout, world, "staging\n1\n", "--data", "delete")

    assert result.returncode == 0, result.stdout + result.stderr
    assert world["destroyed"] and world["data_destroyed"]
    assert says in result.stdout
    assert "no server left to check" not in result.stdout
    assert "your deployment is deleted" in result.stdout


def test_a_partly_recorded_server_still_reports_what_it_cant_check(checkout: Path):
    lasting(checkout, lifetime="disposable")
    world = aws_fakes.new_world(
        outputs={"instance_id": "i-test", "lifetime": "disposable"},
        existing={"i-test": "terminated"},
    )

    result, _ = destroy(checkout, world, "1\n")

    assert result.returncode != 0
    assert "couldn't check the security group" in result.stderr


def test_destroy_rejects_other_arguments(checkout: Path):
    lasting(checkout)

    result, world = destroy(checkout, aws_fakes.new_world(), "", "--data", "keep")

    assert result.returncode != 0
    assert "DATA=delete" in result.stderr
    assert not world["calls"] or not any("plan" in call for call in world["calls"])


def commit_change(running: str) -> dict[str, Any]:
    """A plan that moves the server from commit RUNNING to the one deployed."""
    tags = {"groundline-git-ref": running}
    return {
        "variables": {},
        "resource_changes": [
            {
                "mode": "managed",
                "type": "aws_instance",
                "change": {
                    "actions": ["update"],
                    "before": {"id": "i-test", "tags": tags},
                    "after": {"id": "i-test", "tags": {"groundline-git-ref": "a" * 40}},
                },
            }
        ],
    }


def test_the_plan_says_which_commit_an_upgrade_moves_to(checkout: Path):
    lasting(checkout)
    world = aws_fakes.new_world(
        outputs=RUNNING, plan=commit_change("b" * 40), newer_commit=True
    )

    result, _ = invoke(checkout, "aws-deploy", world, "1\n")

    assert result.returncode == 0, result.stdout + result.stderr
    assert "It's upgraded from bbbbbbb to aaaaaaa." in result.stdout
    assert "rolls it back" not in result.stdout


def test_the_plan_warns_that_an_older_commit_is_a_rollback(checkout: Path):
    lasting(checkout)
    world = aws_fakes.new_world(outputs=RUNNING, plan=commit_change("b" * 40))

    result, _ = invoke(checkout, "aws-deploy", world, "1\n")

    assert result.returncode == 0, result.stdout + result.stderr
    assert "aaaaaaa is older than bbbbbbb, so this rolls it back" in result.stdout
    assert "restore the pre-upgrade snapshot first" in result.stdout


def test_status_says_a_kept_lasting_deployment_has_its_data(checkout: Path):
    lasting(checkout)
    world = aws_fakes.new_world(
        data_outputs={**aws_fakes.DATA_OUTPUTS, "lifetime": "lasting"}
    )

    result, _ = invoke(checkout, "aws-status", world)

    assert result.returncode != 0
    assert "its data and address (1.1.1.1) are kept" in result.stderr
    assert "about $4.05 a month" in result.stderr


def test_status_reports_a_disposable_deploys_leftover_volume_and_address(
    checkout: Path,
):
    # A first deploy canceled at the server's plan leaves them.
    lasting(checkout, name="alice", lifetime="disposable")
    world = aws_fakes.new_world(
        data_outputs={
            **aws_fakes.DATA_OUTPUTS,
            "lifetime": "disposable",
            "data_volume_gib": "20",
        }
    )

    result, _ = invoke(checkout, "aws-status", world)

    assert result.returncode != 0
    assert "left from a deploy that didn't finish" in aws_fakes.flat(result.stderr)
    assert "about $5.25 a month" in aws_fakes.flat(result.stderr)
    assert "make aws-destroy deletes them" in aws_fakes.flat(result.stderr)


def test_canceling_a_first_deploys_server_says_what_stays(checkout: Path):
    lasting(checkout, name="alice", lifetime="disposable")
    world = aws_fakes.new_world(
        plan={
            "variables": {},
            "resource_changes": [
                {
                    "mode": "managed",
                    "type": "aws_instance",
                    "change": {"actions": ["create"], "before": None, "after": {}},
                }
            ],
        },
    )

    result, world = invoke(checkout, "aws-deploy", world, "3\n")

    assert result.returncode != 0
    assert (
        "canceled: no server was created. Its data volume and address stay, "
        "for about $4.05 a month" in aws_fakes.flat(result.stderr)
    )
    assert "make aws-destroy deletes them" in aws_fakes.flat(result.stderr)
