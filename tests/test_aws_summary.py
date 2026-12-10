"""make aws-up's first run shows one summary of guessed settings, and make
aws-settings shows the saved ones.

The guesses follow the branch: on main, a lasting deployment called production
that any IP can reach; on another branch, a disposable one named after you, for
this computer only. A row is changed by its number, and Enter keeps them all.
Changing the lifetime guesses again the rows you left alone. A name a server or
kept data already uses isn't guessed, and is refused when typed. make
aws-settings locks what can't change once the deployment exists, and applies a
change on the commit the server already runs.
"""

import getpass
import json
import re
import time
from pathlib import Path
from typing import Any

import pytest

from tests import aws_fakes
from tests.test_aws_access_modes import checkout, invoke, stub_children

__all__ = ["checkout"]  # the fixture, which pytest finds by its name here

RUNNING_COMMIT = "b" * 40
LASTING_SETTINGS = (
    'deployment_name = "production"\n'
    'budget_alert_email = "alerts@example.com"\n'
    'access_mode = "unrestricted"\n'
    'lifetime = "lasting"\n'
    'auto_terminate_hours = "0"\n'
    'budget_amount = "35"\n'
)


def saved(checkout: Path) -> str:
    return (checkout / "infra/terraform.tfvars").read_text()


def record(checkout: Path) -> dict[str, Any]:
    [path] = sorted((checkout / "infra/runs").glob("*.json"))
    return json.loads(path.read_text())


def last_summary(output: str) -> str:
    """The summary as last shown, flattened."""
    return aws_fakes.flat(output.split("Here they are with your change:")[-1])


def your_username() -> str:
    name = re.sub("[^a-z0-9-]", "", getpass.getuser().lower())[:20]
    return name if re.match("[a-z]", name) else "test"


# --- The guesses ---


def test_on_main_the_guess_is_a_lasting_deployment_called_production(
    checkout: Path,
):
    stub_children(checkout)

    # Enter keeps every guess, then the stored Anthropic API key.
    result, _ = invoke(checkout, "aws-up", aws_fakes.new_world(), "\n\n")

    assert result.returncode == 0, result.stdout + result.stderr
    shown = aws_fakes.flat(result.stdout)
    assert (
        "2) Deployment name production (names its AWS resources, such as "
        "groundline-production)" in shown
    )
    assert "3) Email alerts to alerts@example.com (git config user.email)" in shown
    assert "(guessed because you're on main)" in shown
    assert "7) Branch main, from groundline-dev/groundline" in shown
    text = saved(checkout)
    assert 'deployment_name = "production"' in text
    assert 'lifetime = "lasting"' in text
    assert 'access_mode = "unrestricted"' in text
    assert 'budget_amount = "35"' in text
    decisions = record(checkout)["decisions"]
    for name in ("deployment_name", "lifetime", "access_mode", "budget_amount"):
        assert decisions[name]["source"] == "default", name


def test_on_a_branch_the_guess_is_a_disposable_one_for_this_computer(
    checkout: Path,
):
    # No answer to the summary, so it stops there.
    result, _ = invoke(checkout, "aws-up", aws_fakes.new_world(branch="feature"), "")

    assert result.returncode != 0
    shown = aws_fakes.flat(result.stdout)
    assert f"2) Deployment name {your_username()} (names its AWS resources" in shown
    assert "4) Lifetime disposable: a test deployment" in shown
    assert "(guessed because you're on feature)" in shown
    assert "5) Budget $5 a month" in shown
    assert "6) Access only this computer can reach it (IP-restricted)" in shown
    assert "7) Branch your branch feature" in shown
    assert not (checkout / "infra/terraform.tfvars").exists()


def test_changing_the_lifetime_guesses_again_only_the_rows_you_left(
    checkout: Path,
):
    stub_children(checkout)

    # On a branch: a $20 budget, then a lasting lifetime; Enter keeps the rest
    # and the stored key.
    result, _ = invoke(
        checkout,
        "aws-up",
        aws_fakes.new_world(branch="feature"),
        "5\n20\n4\n2\n\n\n",
    )

    assert result.returncode == 0, result.stdout + result.stderr
    shown = last_summary(result.stdout)
    assert "Deployment name production (changed to match the lifetime)" in shown
    assert "Budget $20 a month" in shown
    assert "Budget $20 a month: you'll get an email" in shown
    assert "API key (changed to match the lifetime)" in shown
    assert "Branch main, from groundline-dev/groundline (changed to match" in shown
    text = saved(checkout)
    assert 'budget_amount = "20"' in text
    assert 'access_mode = "unrestricted"' in text
    decisions = record(checkout)["decisions"]
    assert decisions["budget_amount"] == {"value": "20", "source": "chosen"}
    assert decisions["lifetime"] == {"value": "lasting", "source": "chosen"}
    # Guessed again, but nobody chose them.
    assert decisions["deployment_name"] == {"value": "production", "source": "default"}
    assert decisions["access_mode"]["source"] == "default"


# --- Names already in use ---


@pytest.mark.parametrize(
    "world",
    [
        {"running": [{"name": "production", "lifetime": "lasting"}]},
        {"kept_volumes": ["production"]},
    ],
    ids=["running server", "kept data"],
)
def test_a_name_in_use_is_not_guessed(checkout: Path, world: dict[str, Any]):
    stub_children(checkout)

    result, _ = invoke(checkout, "aws-up", aws_fakes.new_world(**world), "\n\n")

    assert result.returncode == 0, result.stdout + result.stderr
    assert (
        "Deployment name production-2 (production is already used in this project)"
        in aws_fakes.flat(result.stdout)
    )
    assert 'deployment_name = "production-2"' in saved(checkout)


def test_a_name_in_use_is_refused_when_typed(checkout: Path):
    stub_children(checkout)
    world = aws_fakes.new_world(kept_volumes=["staging"])

    result, _ = invoke(checkout, "aws-up", world, "2\nstaging\nstaging2\n\n\n")

    assert result.returncode == 0, result.stdout + result.stderr
    assert (
        "staging is already used in this project: a server or kept data still has "
        "that name. Choose another, such as staging-2."
    ) in aws_fakes.flat(result.stdout)
    assert 'deployment_name = "staging2"' in saved(checkout)


def test_a_saved_name_running_elsewhere_is_guessed_again(checkout: Path):
    (checkout / "infra/terraform.tfvars").write_text(LASTING_SETTINGS)
    stub_children(checkout)
    world = aws_fakes.new_world(
        data_outputs={}, running=[{"name": "production", "lifetime": "disposable"}]
    )

    result, _ = invoke(checkout, "aws-up", world, "\n\n")

    assert result.returncode == 0, result.stdout + result.stderr
    shown = aws_fakes.flat(result.stdout)
    assert (
        "production is already used in this project, so it suggests another name."
        in aws_fakes.flat(result.stderr)
    )
    assert "2) Deployment name production-2" in shown
    assert 'deployment_name = "production-2"' in saved(checkout)
    assert record(checkout)["decisions"]["deployment_name"] == {
        "value": "production-2",
        "source": "default",
    }
    assert (checkout / "aws-deploy-called").exists()


def test_a_lasting_deployment_of_your_branch_needs_its_name_typed(checkout: Path):
    # Lasting, then your branch, then Enter, then the wrong name.
    result, _ = invoke(
        checkout,
        "aws-up",
        aws_fakes.new_world(branch="feature"),
        "4\n2\n7\n2\n\nprod\n",
    )

    assert result.returncode != 0
    assert (
        "Callers rely on the lasting deployment production. Deploying feature puts "
        "code that isn't merged into main in front of them."
    ) in aws_fakes.flat(result.stdout)
    assert "canceled: nothing was created." in result.stderr
    assert not (checkout / "infra/terraform.tfvars").exists()


# --- Changing the AWS project ---

OTHER_ACCOUNT = "210987654321"
# The AWS project row (1), yes to signing in to another project, Enter once
# signed in, Enter to keep the Region, and Enter to open the browser.
CHANGE_PROJECT = "1\ny\n\n\n\n"


def other_project(outputs: dict[str, str], data_outputs: dict[str, str], **fields: Any):
    """A world where this project holds nothing of this folder's, and signing in
    to Project B finds OUTPUTS and DATA_OUTPUTS in this folder's state there."""
    return aws_fakes.new_world(
        data_outputs={},
        login_account=OTHER_ACCOUNT,
        login_account_name="Project B",
        workspaces={OTHER_ACCOUNT: {"outputs": outputs, "data_outputs": data_outputs}},
        **fields,
    )


def test_changing_the_project_to_one_where_this_folders_deployment_runs_stops(
    checkout: Path,
):
    stub_children(checkout)
    world = other_project(
        {"instance_id": "i-b", "lifetime": "disposable"},
        {**aws_fakes.DATA_OUTPUTS, "deployment_name": "shannon"},
        existing={"i-b": "running"},
        running=[{"name": "shannon", "lifetime": "disposable"}],
    )

    # A first run: no infra/terraform.tfvars yet.
    result, world = invoke(checkout, "aws-up", world, CHANGE_PROJECT)

    assert result.returncode == 1, result.stdout + result.stderr
    assert (
        "error: canceled: shannon already has a running server in Project B "
        f"({OTHER_ACCOUNT}). Run make aws-up again to work with it there."
    ) in aws_fakes.flat(result.stderr)
    assert record(checkout)["outcome"] == "canceled"
    assert not (checkout / "infra/terraform.tfvars").exists()
    assert not (checkout / "aws-deploy-called").exists()
    # Nothing went on to guess a name for a new deployment there.
    assert "Here they are with your change" not in result.stdout
    assert "already used" not in result.stdout + result.stderr
    # The project stays chosen, so the next run works with it.
    assert world["account"] == OTHER_ACCOUNT


def test_changing_the_project_to_one_with_this_folders_kept_data_stops(
    checkout: Path,
):
    stub_children(checkout)
    tfvars = checkout / "infra/terraform.tfvars"
    tfvars.write_text(LASTING_SETTINGS)
    world = other_project(
        {},
        {
            **aws_fakes.DATA_OUTPUTS,
            "deployment_name": "production",
            "lifetime": "lasting",
        },
    )

    result, _ = invoke(checkout, "aws-up", world, CHANGE_PROJECT)

    assert result.returncode == 1, result.stdout + result.stderr
    assert (
        "error: canceled: production already has kept data in Project B "
        f"({OTHER_ACCOUNT}). Run make aws-up again to work with it there."
    ) in aws_fakes.flat(result.stderr)
    assert record(checkout)["outcome"] == "canceled"
    assert tfvars.read_text() == LASTING_SETTINGS
    assert not (checkout / "aws-deploy-called").exists()
    assert "Here they are with your change" not in result.stdout


def test_changing_the_project_to_an_empty_one_carries_on(checkout: Path):
    stub_children(checkout)
    world = other_project({}, {})

    # Then Enter keeps the summary and the stored key.
    result, world = invoke(checkout, "aws-up", world, CHANGE_PROJECT + "\n\n")

    assert result.returncode == 0, result.stdout + result.stderr
    assert (
        f"1) AWS project Project B ({OTHER_ACCOUNT}), in eu-north-1 (the project you "
        "just signed in to)"
    ) in last_summary(result.stdout)
    assert (checkout / "aws-deploy-called").exists()
    assert 'deployment_name = "production"' in saved(checkout)
    assert record(checkout)["decisions"]["project"] == {
        "value": f"Project B ({OTHER_ACCOUNT}), eu-north-1",
        "source": "chosen",
    }


# --- Running again after that stop ---

NEW_COMMIT = "a" * 40  # what the fake git says every commit is
MAIN_REPOSITORY = "https://github.com/groundline-dev/groundline.git"


def stub_children_keeping_settings(checkout: Path):
    """stub_children, with aws-deploy also copying the infra/terraform.tfvars
    it was given to deploy-tfvars."""
    stub_children(checkout)
    with (checkout / "scripts/aws-deploy").open("a") as deploy:
        deploy.write(f'cp infra/terraform.tfvars "{checkout}/deploy-tfvars"\n')


def last_record(checkout: Path) -> dict[str, Any]:
    path = sorted((checkout / "infra/runs").glob("*.json"))[-1]
    return json.loads(path.read_text())


def switch_then_run_again(checkout: Path, world: dict[str, Any], answers: str = ""):
    """Change the AWS project in the summary, which stops because this folder's
    deployment is there, then run make aws-up again with ANSWERS. Returns the
    first run's result, then the second's and its world."""
    first, world = invoke(checkout, "aws-up", world, CHANGE_PROJECT)
    assert first.returncode == 1, first.stdout + first.stderr
    assert "Run make aws-up again to work with it there." in aws_fakes.flat(
        first.stderr
    )
    assert world["account"] == OTHER_ACCOUNT
    result, world = invoke(checkout, "aws-up", world, answers)
    return first, result, world


def test_running_again_upgrades_the_deployment_found_under_its_own_name(
    checkout: Path,
):
    stub_children_keeping_settings(checkout)
    (checkout / "infra/terraform.tfvars").write_text(
        'deployment_name = "alice-test"\n'
        'budget_alert_email = "alerts@example.com"\n'
        'access_mode = "restricted"\n'
        'lifetime = "disposable"\n'
    )
    world = other_project(
        {
            "instance_id": "i-b",
            "lifetime": "disposable",
            "git_ref": RUNNING_COMMIT,
            "repository_url": MAIN_REPOSITORY,
            "access_mode": "restricted",
            "app_url": "https://203.0.113.9",
        },
        {
            **aws_fakes.DATA_OUTPUTS,
            "deployment_name": "alice-old",
            "lifetime": "disposable",
        },
        existing={"i-b": "running"},
        running=[{"name": "alice-old", "lifetime": "disposable"}],
    )

    first, result, _ = switch_then_run_again(checkout, world)

    assert "alice-old already has a running server in Project B" in aws_fakes.flat(
        first.stderr
    )
    assert result.returncode == 0, result.stdout + result.stderr
    shown = aws_fakes.flat(result.stdout)
    assert (
        "infra/terraform.tfvars named alice-test, but this folder's deployment in "
        f"Project B ({OTHER_ACCOUNT}) is alice-old, so it works with alice-old"
    ) in aws_fakes.flat(result.stderr)
    assert f"alice-old runs in Project B ({OTHER_ACCOUNT})" in shown
    assert "upgrading alice-old in Project B" in shown
    assert "alice-test" not in shown
    assert "Here's what will be deployed" not in shown
    # aws-deploy is given the deployment's own name, so its plan renames nothing.
    assert 'deployment_name = "alice-old"' in (checkout / "deploy-tfvars").read_text()
    assert 'deployment_name = "alice-old"' in saved(checkout)
    assert "alice-test" not in saved(checkout)
    assert last_record(checkout)["decisions"]["deployment_name"]["value"] == "alice-old"


ALICE_TEST_SETTINGS = (
    'deployment_name = "alice-test"\n'
    'budget_alert_email = "alice@example.com"\n'
    'access_mode = "restricted"\n'
    'lifetime = "disposable"\n'
    'auto_terminate_hours = "8"\n'
    'instance_type = "t4g.xlarge"\n'
)


def test_a_file_naming_another_deployment_gets_the_found_ones_settings(
    checkout: Path,
):
    stub_children_keeping_settings(checkout)
    # The file is for a disposable, restricted alice-test, but this folder's
    # state holds a lasting, unrestricted alice-old.
    (checkout / "infra/terraform.tfvars").write_text(ALICE_TEST_SETTINGS)
    world = aws_fakes.new_world(
        outputs={
            "instance_id": "i-test",
            "deployment_name": "alice-old",
            "lifetime": "lasting",
            "auto_terminate_hours": "0",
            "access_mode": "unrestricted",
            "budget_alert_email": "ops@example.com",
            "budget_amount": "50",
            "git_ref": RUNNING_COMMIT,
            "repository_url": MAIN_REPOSITORY,
            "app_url": "https://203.0.113.7",
        },
        data_outputs={
            **aws_fakes.DATA_OUTPUTS,
            "deployment_name": "alice-old",
            "lifetime": "lasting",
        },
        existing={"i-test": "running"},
        running=[{"name": "alice-old", "lifetime": "lasting"}],
    )

    result, _ = invoke(checkout, "aws-up", world, "\n1\n")

    assert result.returncode == 0, result.stdout + result.stderr
    assert (
        "infra/terraform.tfvars named alice-test, but this folder's deployment in "
        "Test project (123456789012) is alice-old, so it works with alice-old and "
        "saved alice-old's settings from Terraform's state in place of alice-test's."
    ) in aws_fakes.flat(result.stderr)
    # aws-deploy plans alice-old with its own settings, none of alice-test's.
    deployed = (checkout / "deploy-tfvars").read_text()
    for line in (
        'deployment_name = "alice-old"',
        'budget_alert_email = "ops@example.com"',
        'access_mode = "unrestricted"',
        'lifetime = "lasting"',
        'auto_terminate_hours = "0"',
        'budget_amount = "50"',
    ):
        assert line in deployed, line
    for other in ("alice-test", "alice@example.com", "t4g.xlarge", '"restricted"'):
        assert other not in deployed, other
    assert saved(checkout) == deployed


def test_a_cancel_keeps_the_found_deployments_settings(checkout: Path):
    tfvars = checkout / "infra/terraform.tfvars"
    tfvars.write_text(ALICE_TEST_SETTINGS)
    # staging's kept data, which says only its name and lifetime.
    world = aws_fakes.new_world(
        data_outputs={
            **aws_fakes.DATA_OUTPUTS,
            "deployment_name": "staging",
            "lifetime": "lasting",
        },
    )

    # No answer to the summary.
    result, world = invoke(checkout, "aws-up", world)

    assert result.returncode == 1, result.stdout + result.stderr
    assert "infra/terraform.tfvars named alice-test" in aws_fakes.flat(result.stderr)
    assert "canceled: no server was started." in aws_fakes.flat(result.stderr)
    # The file describes staging, with what its state doesn't say guessed as
    # for a first run of a lasting deployment.
    adopted = tfvars.read_text()
    for line in (
        'deployment_name = "staging"',
        'budget_alert_email = "alerts@example.com"',
        'access_mode = "unrestricted"',
        'lifetime = "lasting"',
        'auto_terminate_hours = "0"',
        'budget_amount = "35"',
    ):
        assert line in adopted, line
    assert "alice-test" not in adopted
    assert "t4g.xlarge" not in adopted

    # Run again: a $60 budget, then Enter, and a plan that isn't approved.
    (checkout / "scripts/aws-deploy").write_text("#!/bin/sh\nexit 1\n")
    result, _ = invoke(checkout, "aws-up", world, "2\n60\n\n")

    assert result.returncode == 1, result.stdout + result.stderr
    assert "named alice-test" not in aws_fakes.flat(result.stderr)
    assert "Terraform's state" not in aws_fakes.flat(result.stdout + result.stderr)
    # Only the summary's own change is undone.
    assert tfvars.read_text() == adopted


def test_a_first_run_after_the_stop_works_with_the_running_deployment(
    checkout: Path,
):
    stub_children_keeping_settings(checkout)
    world = other_project(
        {
            "instance_id": "i-b",
            "lifetime": "lasting",
            "auto_terminate_hours": "0",
            "git_ref": NEW_COMMIT,
            "repository_url": MAIN_REPOSITORY,
            "access_mode": "unrestricted",
            "budget_alert_email": "ops@example.com",
            "budget_amount": "50",
            "app_url": "https://203.0.113.9",
        },
        {**aws_fakes.DATA_OUTPUTS, "deployment_name": "staging", "lifetime": "lasting"},
        existing={"i-b": "running"},
        running=[{"name": "staging", "lifetime": "lasting"}],
        ssm_replies=[
            {"when": aws_fakes.COMMIT_PROBE, "stdout": f"finished {NEW_COMMIT}\n"}
        ],
    )

    # A first run: no infra/terraform.tfvars, and the stop leaves none.
    _, result, _ = switch_then_run_again(checkout, world)

    assert result.returncode == 0, result.stdout + result.stderr
    shown = aws_fakes.flat(result.stdout)
    assert "Here's what will be deployed" not in shown
    assert "Deployment name production" not in shown
    assert "nothing was created" not in result.stderr
    assert (
        "ok: Already up to date: staging runs the latest main, aaaaaaa, with your "
        "access, app settings, budget and email alerts."
    ) in shown
    assert not (checkout / "aws-deploy-called").exists()
    # Its settings, from Terraform's state, so later runs work with it too.
    text = saved(checkout)
    for line in (
        'deployment_name = "staging"',
        'budget_alert_email = "ops@example.com"',
        'access_mode = "unrestricted"',
        'lifetime = "lasting"',
        'auto_terminate_hours = "0"',
        'budget_amount = "50"',
    ):
        assert line in text, line


def kept_data_elsewhere() -> dict[str, Any]:
    """A world where Project B holds staging's kept data, and no server."""
    return other_project(
        {},
        {**aws_fakes.DATA_OUTPUTS, "deployment_name": "staging", "lifetime": "lasting"},
    )


def test_a_first_run_after_the_stop_gives_kept_data_a_new_server(checkout: Path):
    stub_children_keeping_settings(checkout)

    # Enter keeps the kept deployment's settings.
    _, result, _ = switch_then_run_again(checkout, kept_data_elsewhere(), "\n")

    assert result.returncode == 0, result.stdout + result.stderr
    shown = aws_fakes.flat(result.stdout)
    assert "Here's what will be deployed" not in shown
    assert "staging has no server. Its data volume and address were kept" in shown
    assert "Deployment name staging (can't change once the deployment exists)" in shown
    assert f"a new server for staging in Project B ({OTHER_ACCOUNT})" in shown
    deployed = (checkout / "deploy-tfvars").read_text()
    assert 'deployment_name = "staging"' in deployed
    assert 'lifetime = "lasting"' in deployed


def test_canceling_a_first_run_after_the_stop_leaves_the_kept_data(checkout: Path):
    stub_children(checkout)

    # No answer to the kept deployment's summary.
    _, result, _ = switch_then_run_again(checkout, kept_data_elsewhere())

    assert result.returncode == 1, result.stdout + result.stderr
    assert (
        "canceled: no server was started. staging's data and address are unchanged."
    ) in aws_fakes.flat(result.stderr)
    assert "nothing was created" not in result.stderr
    # The settings found stay saved, so the next run works with staging.
    text = saved(checkout)
    assert 'deployment_name = "staging"' in text
    assert 'lifetime = "lasting"' in text


def test_a_new_folder_gets_the_guessed_summary_when_this_project_has_nothing(
    checkout: Path,
):
    stub_children(checkout)
    # This folder's deployment is in another project, not the one signed in to.
    world = aws_fakes.new_world(
        data_outputs={},
        workspaces={
            OTHER_ACCOUNT: {
                "outputs": {"instance_id": "i-b"},
                "data_outputs": {
                    **aws_fakes.DATA_OUTPUTS,
                    "deployment_name": "staging",
                },
            }
        },
    )

    result, _ = invoke(checkout, "aws-up", world, "\n\n")

    assert result.returncode == 0, result.stdout + result.stderr
    shown = aws_fakes.flat(result.stdout)
    assert "Here's what will be deployed, guessed from your AWS sign-in" in shown
    assert "2) Deployment name production (names its AWS resources" in shown
    assert "staging" not in shown
    assert 'deployment_name = "production"' in saved(checkout)


# --- make aws-settings ---


def running_world(**fields: Any) -> dict[str, Any]:
    return aws_fakes.new_world(
        outputs={
            "instance_id": "i-test",
            "git_ref": RUNNING_COMMIT,
            "repository_url": "https://github.com/groundline-dev/groundline.git",
            "app_url": "https://203.0.113.7",
        },
        existing={"i-test": "running"},
        **fields,
    )


def settings_checkout(checkout: Path, deploy: str = "") -> Path:
    """A lasting deployment's settings, and a stand-in aws-deploy that says
    what it was given; DEPLOY runs after that."""
    (checkout / "infra/terraform.tfvars").write_text(LASTING_SETTINGS)
    (checkout / "scripts/aws-deploy").write_text(
        "#!/bin/bash\n"
        f'echo "$REF" >"{checkout}/deploy-ref"\n'
        f'cp infra/terraform.tfvars "{checkout}/deploy-tfvars"\n'
        f"{deploy}\n"
    )
    (checkout / "scripts/aws-smoke-test").write_text("#!/bin/sh\n")
    return checkout


APPROVE = (
    'jq ".plan.approved = true" "$GROUNDLINE_RUN_STATE" >approved '
    '&& mv approved "$GROUNDLINE_RUN_STATE"'
)


def test_settings_lock_what_cant_change_and_keep_the_commit(checkout: Path):
    settings_checkout(checkout, APPROVE)

    # A $50 budget, then Enter.
    result, _ = invoke(checkout, "aws-settings", running_world(), "2\n50\n\n")

    assert result.returncode == 0, result.stdout + result.stderr
    shown = aws_fakes.flat(result.stdout)
    assert (
        "Deployment name production (can't change once the deployment exists)" in shown
    )
    assert "1) Email alerts to alerts@example.com" in shown
    assert "2) Budget $35 a month" in shown
    assert "3) Access open to any IP over HTTPS" in shown
    assert "Lifetime lasting" in shown and "1) Lifetime" not in shown
    assert "budget: $35 → $50 a month" in shown
    assert "ok: production runs with its new settings at https://203.0.113.7" in shown
    # It leaves the server running, so it ends with what to do next.
    assert "\nWhat next\n" in result.stdout
    assert result.stdout.index("runs with its new settings") < result.stdout.index(
        "\nWhat next\n"
    )
    # Applied on the commit it runs, with the new budget saved first.
    assert (checkout / "deploy-ref").read_text().strip() == RUNNING_COMMIT
    assert 'budget_amount = "50"' in (checkout / "deploy-tfvars").read_text()
    assert 'budget_amount = "50"' in saved(checkout)
    decisions = record(checkout)["decisions"]
    assert decisions["budget_amount"] == {"value": "50", "source": "chosen"}
    assert decisions["deployment_name"]["source"] == "previous"
    assert decisions["git_ref"]["source"] == "previous"


def test_settings_keep_the_commit_the_server_reports(checkout: Path):
    settings_checkout(checkout, APPROVE)
    server_commit = "c" * 40
    world = running_world(
        ssm_replies=[
            {"when": aws_fakes.COMMIT_PROBE, "stdout": f"finished {server_commit}\n"}
        ],
    )

    result, _ = invoke(checkout, "aws-settings", world, "2\n50\n\n")

    assert result.returncode == 0, result.stdout + result.stderr
    assert "production keeps running ccccccc" in aws_fakes.flat(result.stdout)
    assert (checkout / "deploy-ref").read_text().strip() == server_commit
    assert record(checkout)["decisions"]["git_ref"]["value"] == server_commit


@pytest.mark.parametrize(
    ("reply", "message"),
    [
        (
            f"unfinished {RUNNING_COMMIT} {'c' * 40}\n",
            "the upgrade to bbbbbbb didn't finish, or is still running. "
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
def test_settings_stop_before_the_summary_if_the_server_isnt_ready(
    checkout: Path, reply: str, message: str
):
    settings_checkout(checkout)
    world = running_world(
        ssm_replies=[{"when": aws_fakes.COMMIT_PROBE, "stdout": reply}]
    )

    result, _ = invoke(checkout, "aws-settings", world, "2\n50\n\n")

    assert result.returncode == 1
    assert f"error: {message}" in aws_fakes.flat(result.stderr)
    assert "settings, as saved" not in result.stdout
    assert not (checkout / "deploy-ref").exists()
    assert saved(checkout) == LASTING_SETTINGS


def test_settings_use_terraform_if_ssm_cant_answer(checkout: Path):
    settings_checkout(checkout, APPROVE)
    world = running_world(
        ssm_replies=[{"when": aws_fakes.COMMIT_PROBE, "status": "Failed"}]
    )

    result, _ = invoke(checkout, "aws-settings", world, "2\n50\n\n")

    assert result.returncode == 0, result.stdout + result.stderr
    warning = (
        "warning: couldn't ask the server which commit it runs. "
        "Using Terraform's record."
    )
    assert aws_fakes.flat(result.stderr).count(warning) == 1
    assert (checkout / "deploy-ref").read_text().strip() == RUNNING_COMMIT


def test_settings_put_the_file_back_if_the_plan_isnt_approved(checkout: Path):
    settings_checkout(checkout, "exit 1")

    # Access for this computer only, then Enter; aws-deploy stops unapproved.
    result, _ = invoke(checkout, "aws-settings", running_world(), "3\n1\n\n")

    assert result.returncode != 0
    assert 'access_mode = "restricted"' in (checkout / "deploy-tfvars").read_text()
    assert saved(checkout) == LASTING_SETTINGS


def test_eof_at_a_running_deployments_settings_summary(checkout: Path):
    settings_checkout(checkout)

    result, _ = invoke(checkout, "aws-settings", running_world())

    assert result.returncode == 1
    assert 'canceled: no answer to "Change one by number' in result.stderr
    assert "canceled: production keeps running what it runs now" in result.stderr
    assert saved(checkout) == LASTING_SETTINGS
    assert record(checkout)["outcome"] == "canceled"


def test_eof_at_the_first_runs_anthropic_api_key_question(checkout: Path):
    world = aws_fakes.new_world(data_outputs={}, parameter_exists=False)

    result, world = invoke(checkout, "aws-up", world, "\n")

    assert result.returncode == 1
    assert (
        'canceled: no answer to "Paste an Anthropic API key for the server, or '
        'press Enter to skip"'
    ) in aws_fakes.flat(result.stderr)
    assert "canceled: nothing was created." in result.stderr
    assert not (checkout / "infra/terraform.tfvars").exists()
    assert not world["parameter_exists"]
    assert record(checkout)["outcome"] == "canceled"


@pytest.mark.parametrize("deployed_budget", ["", "35"], ids=["no output", "same"])
def test_settings_with_nothing_changed_deploy_nothing(
    checkout: Path, deployed_budget: str
):
    settings_checkout(checkout)
    settings_file = checkout / "infra/terraform.tfvars"
    settings_file.write_text(LASTING_SETTINGS.replace('"35"', '"35.00"'))
    world = running_world()
    world["outputs"]["budget_amount"] = deployed_budget

    result, _ = invoke(checkout, "aws-settings", world, "\n")

    assert result.returncode == 0, result.stdout + result.stderr
    assert "ok: nothing changed: production keeps its settings." in result.stdout
    assert "\nWhat next\n" in result.stdout
    assert not (checkout / "deploy-ref").exists()
    assert record(checkout)["plan"]["summary"] == ["nothing to change"]


def test_settings_applies_saved_email_when_the_deployed_email_differs(checkout: Path):
    (checkout / "infra/terraform.tfvars").write_text(LASTING_SETTINGS)
    (checkout / "scripts/aws-smoke-test").write_text("#!/bin/sh\n")
    world = running_world(
        plan={
            "variables": {},
            "resource_changes": [
                {
                    "mode": "managed",
                    "type": "aws_budgets_budget",
                    "change": {"actions": ["update"]},
                }
            ],
        },
        pending_outputs={"budget_alert_email": "alerts@example.com"},
    )
    world["outputs"].update(
        auto_terminate_hours="0",
        budget_alert_email="old@example.com",
        budget_amount="35",
        access_mode="unrestricted",
        lifetime="lasting",
    )

    result, world = invoke(checkout, "aws-settings", world, "\n1\n")

    assert result.returncode == 0, result.stdout + result.stderr
    shown = aws_fakes.flat(result.stdout)
    assert "email alerts to: old@example.com → alerts@example.com" in shown
    assert "nothing changed" not in shown
    assert world["outputs"]["budget_alert_email"] == "alerts@example.com"
    assert record(checkout)["plan"]["approved"] is True


def test_settings_need_a_running_server(checkout: Path):
    settings_checkout(checkout)

    result, _ = invoke(checkout, "aws-settings", aws_fakes.new_world())

    assert result.returncode != 0
    assert "production has no server in Test project (123456789012)" in (
        aws_fakes.flat(result.stderr)
    )
    assert not (checkout / "deploy-ref").exists()


@pytest.mark.parametrize(
    ("allowed", "changed"),
    [("203.0.113.5/32", True), ("198.51.100.20/32", False)],
    ids=["another IP", "this computer's IP"],
)
def test_settings_compare_the_allowed_ip_with_this_computers(
    checkout: Path, allowed: str, changed: bool
):
    settings_checkout(checkout, APPROVE)
    restricted = LASTING_SETTINGS.replace('"unrestricted"', '"restricted"')
    (checkout / "infra/terraform.tfvars").write_text(restricted)
    world = running_world()
    world["outputs"].update(
        access_mode="restricted",
        allowed_cidr=allowed,
        budget_alert_email="alerts@example.com",
        budget_amount="35",
    )

    # Enter keeps every row; the fake's public IP is 198.51.100.20.
    result, _ = invoke(checkout, "aws-settings", world, "\n")

    assert result.returncode == 0, result.stdout + result.stderr
    shown = aws_fakes.flat(result.stdout)
    if changed:
        assert "allowed IP: 203.0.113.5 → 198.51.100.20 (this computer)" in shown
        assert "nothing changed" not in shown
        assert (checkout / "deploy-ref").read_text().strip() == RUNNING_COMMIT
    else:
        assert "allowed IP" not in shown
        assert "ok: nothing changed: production keeps its settings." in shown
        assert not (checkout / "deploy-ref").exists()


def test_settings_keep_a_disposable_servers_deadline(checkout: Path):
    (checkout / "infra/terraform.tfvars").write_text(
        'deployment_name = "alice"\n'
        'budget_alert_email = "alerts@example.com"\n'
        'access_mode = "unrestricted"\n'
        'lifetime = "disposable"\n'
        'auto_terminate_hours = "8"\n'
    )
    (checkout / "scripts/aws-smoke-test").write_text("#!/bin/sh\n")
    world = running_world(
        plan={
            "variables": {},
            "resource_changes": [
                {
                    "mode": "managed",
                    "type": "aws_budgets_budget",
                    "change": {"actions": ["update"]},
                }
            ],
        },
    )
    world["outputs"].update(
        auto_terminate_hours="8",
        budget_alert_email="alerts@example.com",
        budget_amount="5",
        access_mode="unrestricted",
        lifetime="disposable",
    )
    # The deadline it kept, as the server's deadline file holds it.
    in_three_hours = int(time.time()) + 3 * 3600 + 30
    world["ssm_replies"] = [
        {
            "when": "terminate-at",
            "stdout": f"finished {RUNNING_COMMIT}\n{in_three_hours}\n",
        }
    ]

    # A $10 budget, Enter, then make the changes.
    result, world = invoke(checkout, "aws-settings", world, "2\n10\n\n1\n")

    assert result.returncode == 0, result.stdout + result.stderr
    [upgrade] = [
        c["script"] for c in world["commands"] if "infra/server/apply" in c["script"]
    ]
    steps = json.loads(upgrade)["commands"][0]
    assert "terminate-at" not in steps
    # It says when it still terminates itself, not that the time limit starts again.
    shown = aws_fakes.flat(result.stdout)
    assert re.search(
        r"It terminates itself, with its data, at [^(]+\(3 h 0 min from now\)\.",
        shown,
    ), shown
