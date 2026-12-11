"""Run the AWS scripts against stand-in `aws` and `terraform` commands.

These check the scripts' own logic on paths that are slow or costly to cause
on a real server: the test API key is revoked even when a check fails, the
live smoke test stops before doing anything when the Anthropic parameter is
missing, the teardown deletes the deployment's Anthropic parameter and fails
when something survived or AWS can't say, and a server that terminated itself
gets the reminder to run make aws-destroy. They also check the layout rules
in scripts/aws-common.sh that a test can see: every run ends with a blank line,
and each command that leaves the server running ends with "What next".
A local HTTP server plays the app.

The stand-ins (tests/aws_fakes.py) answer the way the real tools do, but only
the real run against AWS (docs/deploying-to-aws.md) shows that the
scripts' AWS calls are right.
"""

import json
import os
import shutil
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from tests import aws_fakes

ROOT = Path(__file__).resolve().parents[1]
SMOKE_TEST = ROOT / "scripts" / "aws-smoke-test"
DESTROY = ROOT / "scripts" / "aws-destroy"
PROJECT = ROOT / "scripts" / "aws-project"
STATUS = ROOT / "scripts" / "aws-status"
RESET_DEADLINE = ROOT / "scripts" / "aws-reset-deadline"

INSTANCE = "i-0123456789abcdef0"
GROUP = "sg-0123456789abcdef0"
KEY_ID = "5b0b8f9e-6f4e-4d8a-9c55-0b7f0e3c1a2d"
KEY = "gl_smoketestsecret"
OTHER_ACCOUNT = "111111111111"
"""An AWS project other than the stand-in's own (123456789012)."""
PARAMETER = "/groundline/alice/anthropic-api-key"

KEYS_CREATE_OUTPUT = (
    "Name: aws-smoke-test\n"
    f"ID: {KEY_ID}\n"
    "Expires: never\n"
    "Copy the API key now; it cannot be retrieved later.\n"
    f"API key: {KEY}\n"
)
"""What `groundline-core keys create` prints (src/groundline_core/keys_cli.py)."""


@dataclass
class FakeApp:
    """Answers /health with 200, POST /v1/omissions with what `statuses` gives
    for the Bearer token, and POST /v1/commissions with 200 for the test key and
    401 otherwise. Records each request."""

    statuses: dict[str, int] = field(default_factory=lambda: {KEY: 422, "default": 401})
    requests: list[tuple[str, str]] = field(default_factory=lambda: [])
    url: str = ""
    health_status: int = 200


@pytest.fixture
def app() -> Iterator[FakeApp]:
    fake = FakeApp()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            pass

        def answer(self, status: int) -> None:
            self.send_response(status)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_GET(self) -> None:
            fake.requests.append(("GET", self.path))
            self.answer(fake.health_status if self.path == "/health" else 404)

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            self.rfile.read(length)
            fake.requests.append(("POST", self.path))
            token = (self.headers.get("Authorization") or "").removeprefix("Bearer ")
            if self.path == "/v1/omissions":
                self.answer(fake.statuses.get(token, fake.statuses["default"]))
            elif self.path == "/v1/commissions":
                self.answer(200 if token == KEY else 401)
            else:
                self.answer(404)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    fake.url = f"http://127.0.0.1:{server.server_address[1]}"
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield fake
    server.shutdown()
    server.server_close()


@dataclass
class Run:
    returncode: int
    output: str
    world: dict[str, Any]

    def sent_commands(self) -> list[str]:
        """The shell commands each `aws ssm send-command` asked the server to run."""
        return [command["script"] for command in self.world["commands"]]


def run(
    script: Path,
    tmp_path: Path,
    world: dict[str, Any],
    *args: str,
    answer: str = "",
) -> Run:
    """Run the script against the stand-ins, typing answer at its prompts."""
    assert script.is_file(), f"{script.relative_to(ROOT)} is missing"
    # Scripts cd to their checkout and inspect its Terraform workspaces. Keep
    # real deployment state out of these offline tests, as in the wizard tests.
    checkout = tmp_path / "checkout"
    shutil.copytree(ROOT / "scripts", checkout / "scripts", dirs_exist_ok=True)
    (checkout / "infra").mkdir(exist_ok=True)
    if world.get("saved_settings"):
        (checkout / "infra/terraform.tfvars").write_text(world["saved_settings"])
    # A server of yours that Terraform recorded in each of these other projects.
    for account in world.get("other_deployments", []):
        workspace = checkout / "infra/terraform.tfstate.d" / account
        workspace.mkdir(parents=True, exist_ok=True)
        (workspace / "terraform.tfstate").write_text(
            json.dumps({"outputs": {"instance_id": {"value": "i-0other"}}})
        )
    world_path = tmp_path / "world.json"
    world_path.write_text(json.dumps(world))
    env = {
        **os.environ,
        **aws_fakes.install(tmp_path / "bin", world_path),
        "PATH": f"{tmp_path / 'bin'}{os.pathsep}{os.environ['PATH']}",
        # Set, so the scripts don't read the profile make aws-up saved here.
        "AWS_PROFILE": "test",
    }
    if "smoke_app_url" in world:
        # Stand in for the public TLS boundary in these shell/auth-cleanup
        # tests only. The separate real Caddy/ACME harness verifies TLS and IP
        # access; production curl commands must still require HTTPS.
        real_curl = shutil.which("curl")
        assert real_curl
        (tmp_path / "bin/uv").write_text("#!/bin/sh\nexit 0\n")
        (tmp_path / "bin/uv").chmod(0o755)
        curl_source = f"""#!{sys.executable}
import subprocess, sys
args = sys.argv[1:]
assert '--insecure' not in args and '-k' not in args
assert args[args.index('--proto') + 1] == '=https'
local_url = {world["smoke_app_url"]!r}
args = ['=http' if arg == '=https' else
        arg.replace('https://1.1.1.1', local_url) for arg in args]
raise SystemExit(subprocess.run([{real_curl!r}, *args]).returncode)
"""
        (tmp_path / "bin/curl").write_text(curl_source)
        (tmp_path / "bin/curl").chmod(0o755)
    env.pop("AWS_REGION", None)
    # Unset, so the script counts as the one you ran and prints what_next.
    env.pop("GROUNDLINE_AWS_SCRIPT", None)
    finished = subprocess.run(
        [str(checkout / "scripts" / script.name), *args],
        cwd=checkout,
        env=env,
        input=answer,
        # One stream, so the output is in the order a terminal shows it.
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        timeout=120,
    )
    return Run(
        finished.returncode,
        finished.stdout,
        json.loads(world_path.read_text()),
    )


def smoke_world(app: FakeApp, **fields: Any) -> dict[str, Any]:
    fields.setdefault("existing", {INSTANCE: "running"})
    return aws_fakes.new_world(
        outputs={
            "instance_id": INSTANCE,
            "region": "eu-north-1",
            "app_url": "https://1.1.1.1",
            "public_ip": "1.1.1.1",
            "access_mode": "restricted",
            "allowed_cidr": "203.0.113.7/32",
            "anthropic_parameter_name": PARAMETER,
        },
        smoke_app_url=app.url,
        ssm_replies=[
            {"when": "keys create", "stdout": KEYS_CREATE_OUTPUT},
            {"when": "keys revoke", "stdout": f"Revoked: {KEY_ID} (aws-smoke-test)\n"},
        ],
        **fields,
    )


def test_the_smoke_test_passes_and_revokes_its_key(app: FakeApp, tmp_path: Path):
    result = run(SMOKE_TEST, tmp_path, smoke_world(app))

    assert result.returncode == 0, result.output
    assert ("GET", "/health") in app.requests
    assert app.requests.count(("POST", "/v1/omissions")) == 2
    assert not any(path == "/v1/commissions" for _, path in app.requests)
    commands = result.sent_commands()
    assert any("keys create" in command for command in commands)
    assert any(f"keys revoke {KEY_ID}" in command for command in commands)


def test_the_smoke_test_fails_and_still_revokes_when_the_key_is_refused(
    app: FakeApp, tmp_path: Path
):
    """A working key left on the server is also left in SSM's command history."""
    app.statuses = {"default": 401}

    result = run(SMOKE_TEST, tmp_path, smoke_world(app))

    assert result.returncode != 0, result.output
    assert "401" in result.output
    assert any(f"keys revoke {KEY_ID}" in c for c in result.sent_commands())


def test_the_live_smoke_test_stops_first_without_the_anthropic_parameter(
    app: FakeApp, tmp_path: Path
):
    result = run(
        SMOKE_TEST, tmp_path, smoke_world(app, parameter_exists=False), "--live"
    )

    assert result.returncode != 0, result.output
    assert PARAMETER in result.output
    assert not result.sent_commands(), "it created a key before checking"
    assert not any(path == "/v1/commissions" for _, path in app.requests)


def test_the_live_smoke_test_sends_the_test_key_with_its_commission_check(
    app: FakeApp, tmp_path: Path
):
    """Commission checks need an API key, like omission checks."""
    result = run(SMOKE_TEST, tmp_path, smoke_world(app), "--live")

    assert result.returncode == 0, result.output
    assert ("POST", "/v1/commissions") in app.requests
    assert any(f"keys revoke {KEY_ID}" in c for c in result.sent_commands())
    # It called the model, so it doesn't say it didn't.
    assert "ok: all checks passed.\n" in result.output
    assert "Model calls were not tested" not in result.output


DESTROY_OUTPUTS = {
    "instance_id": INSTANCE,
    "region": "eu-north-1",
    "security_group_id": GROUP,
    "iam_role_name": "groundline-instance",
    "instance_profile_name": "groundline-instance",
    "budget_name": "groundline-monthly",
    "anthropic_parameter_name": PARAMETER,
}


def test_the_smoke_test_stops_with_a_reminder_when_the_server_terminated(
    app: FakeApp, tmp_path: Path
):
    result = run(
        SMOKE_TEST, tmp_path, smoke_world(app, existing={INSTANCE: "terminated"})
    )

    assert result.returncode != 0, result.output
    assert "make aws-destroy" in result.output
    assert app.requests == [], "it shouldn't wait for /health on a terminated server"
    assert result.sent_commands() == []


def deadline_world(state: str, deadline: str, **fields: Any) -> dict[str, Any]:
    """A deployed server in STATE whose deadline file holds DEADLINE."""
    return aws_fakes.new_world(
        outputs={
            "instance_id": INSTANCE,
            "region": "eu-north-1",
            "app_url": "https://203.0.113.7",
            "access_mode": "restricted",
            "auto_terminate_hours": "8",
        },
        existing={INSTANCE: state},
        ssm_replies=[
            {
                "when": aws_fakes.COMMIT_PROBE,
                "stdout": f"finished {'a' * 40}\n{deadline}\n",
            },
            {"when": "terminate-at", "stdout": f"{deadline}\n"},
        ],
        **fields,
    )


def test_status_shows_the_deadline_and_how_to_reset_it(tmp_path: Path):
    in_two_hours = str(int(time.time()) + 2 * 3600)

    result = run(STATUS, tmp_path, deadline_world("running", in_two_hours))

    assert result.returncode == 0, result.output
    assert "terminates itself" in result.output
    assert "h " in result.output and "from now" in result.output
    assert "make aws-reset-deadline" in result.output


def test_status_says_when_there_is_no_time_limit(tmp_path: Path):
    result = run(STATUS, tmp_path, deadline_world("running", "none"))

    assert result.returncode == 0, result.output
    assert "no time limit" in result.output


def test_status_reminds_to_destroy_a_server_that_terminated(tmp_path: Path):
    result = run(STATUS, tmp_path, deadline_world("terminated", "0"))

    assert result.returncode != 0, result.output
    assert "make aws-destroy" in result.output
    assert result.sent_commands() == []


def test_status_separates_other_project_notices_after_a_terminated_server(
    tmp_path: Path,
):
    accounts = ("234567890123", "345678901234")
    workspaces = tmp_path / "checkout/infra/terraform.tfstate.d"
    for account in accounts:
        state = workspaces / account / "terraform.tfstate"
        state.parent.mkdir(parents=True)
        state.write_text(json.dumps({"outputs": {"instance_id": {"value": INSTANCE}}}))

    result = run(STATUS, tmp_path, deadline_world("terminated", "0"))

    assert result.returncode == 1, result.output
    assert "\n\n\n" not in result.output
    assert "has terminated" in result.output
    for account in accounts:
        assert (
            f"\n\nYou also have a test deployment in account {account}."
            in result.output
        )
    assert result.output.endswith("Needs attention: see above.\n\n")


def test_reset_deadline_moves_the_deadline_to_the_limit_from_now_by_default(
    tmp_path: Path,
):
    in_eight_hours = str(int(time.time()) + 8 * 3600)

    result = run(RESET_DEADLINE, tmp_path, deadline_world("running", in_eight_hours))

    assert result.returncode == 0, result.output
    [command] = result.sent_commands()
    assert "+ 28800" in command, command
    assert "-gt" in command, "it should never move the deadline earlier"
    assert "terminates itself" in result.output


def test_reset_deadline_refuses_more_hours_than_the_limit(tmp_path: Path):
    result = run(RESET_DEADLINE, tmp_path, deadline_world("running", "0"), "9")

    assert result.returncode != 0, result.output
    assert "1 to 8" in result.output
    assert result.sent_commands() == []


def test_reset_deadline_reminds_to_destroy_a_server_that_terminated(tmp_path: Path):
    result = run(RESET_DEADLINE, tmp_path, deadline_world("terminated", "0"))

    assert result.returncode != 0, result.output
    assert "make aws-destroy" in result.output
    assert result.sent_commands() == []


def deleted_parameters(result: Run) -> list[str]:
    """The parameters each `aws ssm delete-parameter` named."""
    return [
        call[call.index("--name") + 1]
        for call in result.world["calls"]
        if call[:3] == ["aws", "ssm", "delete-parameter"]
    ]


def test_destroy_checks_everything_is_gone_and_deletes_the_parameter(tmp_path: Path):
    world = aws_fakes.new_world(
        outputs=DESTROY_OUTPUTS, existing={INSTANCE: "terminated"}
    )

    result = run(DESTROY, tmp_path, world, answer="1\n")

    assert result.returncode == 0, result.output
    # One question covers the server and the data volume and address.
    assert result.output.count("1) Make these changes") == 1
    assert f"delete your server ({INSTANCE})." in result.output
    assert "delete its data volume (vol-0123456789abcdef0)" in result.output
    assert "release its address" in result.output
    assert result.world["destroyed"] and result.world["data_destroyed"]
    assert "data volume vol-0123456789abcdef0 is gone" in result.output
    assert "Elastic IP eipalloc-0123456789abcdef0 is gone" in result.output
    assert deleted_parameters(result) == [PARAMETER]
    assert not result.world["parameter_exists"]
    assert "Revoke it in the Anthropic Console" in result.output


def test_destroy_deletes_a_server_made_before_data_volumes(tmp_path: Path):
    """A server from before data volumes has no infra/data/ state, so there's
    no data volume or address to delete or check."""
    world = aws_fakes.new_world(
        outputs=DESTROY_OUTPUTS, data_outputs={}, existing={INSTANCE: "terminated"}
    )

    result = run(DESTROY, tmp_path, world, answer="1\n")

    assert result.returncode == 0, result.output
    assert result.world["destroyed"]
    assert (
        "data volume" not in result.output.split("Checking that everything is gone")[1]
    )


def test_destroy_passes_when_no_anthropic_key_was_stored(tmp_path: Path):
    world = aws_fakes.new_world(
        outputs=DESTROY_OUTPUTS,
        existing={INSTANCE: "terminated"},
        parameter_exists=False,
    )

    result = run(DESTROY, tmp_path, world, answer="1\n")

    assert result.returncode == 0, result.output
    assert "no Anthropic API key was stored" in result.output


def test_destroy_needs_no_terraform_tfvars_settings(tmp_path: Path):
    """The fake Terraform, like the real one, fails when a required variable has
    no value, and the script can't count on infra/terraform.tfvars being there."""
    world = aws_fakes.new_world(
        outputs=DESTROY_OUTPUTS, existing={INSTANCE: "terminated"}
    )

    result = run(DESTROY, tmp_path, world, answer="1\n")

    assert result.returncode == 0, result.output
    assert "No value for required variable" not in result.output


def test_destroy_fails_when_the_key_cannot_be_deleted_and_nothing_else_is_left(
    tmp_path: Path,
):
    """With no resources in Terraform's state, a key that couldn't be deleted
    still fails the run. Terraform names the key's parameter in an output, so the
    test doesn't depend on a deployment_name in the developer's tfvars file."""
    world = aws_fakes.new_world(
        outputs={"anthropic_parameter_name": PARAMETER},
        data_outputs={},
        delete_parameter_error="AccessDeniedException",
    )

    result = run(DESTROY, tmp_path, world, answer="1\n")

    assert result.returncode != 0, result.output
    assert "AccessDeniedException" in result.output
    assert "may still be stored" in result.output


def test_destroy_fails_when_the_instance_is_still_running(tmp_path: Path):
    world = aws_fakes.new_world(outputs=DESTROY_OUTPUTS, existing={INSTANCE: "running"})

    result = run(DESTROY, tmp_path, world, answer="1\n")

    assert result.returncode != 0, result.output
    assert INSTANCE in result.output


def test_an_expired_sign_in_says_to_run_make_aws_project(tmp_path: Path):
    """Not the AWS CLI's own advice to run aws login, which signs in another profile."""
    world = aws_fakes.new_world(outputs=DESTROY_OUTPUTS, error="ExpiredToken")

    result = run(DESTROY, tmp_path, world, answer="1\n")

    assert result.returncode != 0, result.output
    assert "Run make aws-project to sign in again" in result.output
    assert "aws login" not in result.output


def test_destroy_deletes_nothing_when_canceled(tmp_path: Path):
    world = aws_fakes.new_world(outputs=DESTROY_OUTPUTS)

    result = run(DESTROY, tmp_path, world, answer="3\n")

    assert result.returncode != 0, result.output
    assert "canceled: nothing changed" in result.output
    assert not result.world["destroyed"]
    assert deleted_parameters(result) == []


@pytest.mark.parametrize(("answer", "destroyed"), [("2\n1\n", True), ("2\n2\n", False)])
def test_destroy_asks_again_after_showing_the_full_plan(
    tmp_path: Path, answer: str, destroyed: bool
):
    world = aws_fakes.new_world(
        outputs=DESTROY_OUTPUTS, existing={INSTANCE: "terminated"}
    )

    result = run(DESTROY, tmp_path, world, answer=answer)

    assert "# aws_instance.server must be replaced" in result.output
    assert "# forces replacement" in result.output
    assert "Plan: 1 to add, 0 to change, 1 to destroy." in result.output
    assert 'instance_type      = "t4g.small"' not in result.output
    assert result.output.count("Show Terraform's plan first") == 1
    assert (result.returncode == 0) == destroyed, result.output
    assert result.world["destroyed"] == destroyed


def test_destroy_deletes_nothing_when_enter_is_pressed(tmp_path: Path):
    world = aws_fakes.new_world(outputs=DESTROY_OUTPUTS)

    result = run(DESTROY, tmp_path, world, answer="\n")

    assert result.returncode != 0, result.output
    assert "Enter a number from 1 to 3" in result.output
    assert not result.world["destroyed"]
    assert deleted_parameters(result) == []


def test_deployment_name_is_empty_without_terraform_tfvars(tmp_path: Path):
    """With no infra/terraform.tfvars, such as before make aws-up writes it,
    deployment_name returns nothing instead of stopping the script. It runs in
    an empty folder, so the developer's own terraform.tfvars can't hide this."""
    finished = subprocess.run(
        [
            "bash",
            "-c",
            'set -euo pipefail; source "$1"; '
            'name="$(deployment_name)"; echo "name=$name"',
            "_",
            str(ROOT / "scripts" / "aws-common.sh"),
        ],
        cwd=tmp_path,
        capture_output=True,
        text=True,
    )

    assert finished.returncode == 0, finished.stderr
    assert finished.stdout.strip() == "name="


def _common(tmp_path: Path, script: str) -> subprocess.CompletedProcess[str]:
    """Run SCRIPT in tmp_path after sourcing scripts/aws-common.sh."""
    return subprocess.run(
        [
            "bash",
            "-c",
            f'set -euo pipefail; source "$1"; {script}',
            "_",
            str(ROOT / "scripts" / "aws-common.sh"),
        ],
        cwd=tmp_path,
        capture_output=True,
        text=True,
    )


def test_tfvars_value_reads_quoted_and_bare_values_and_the_last_line_wins(
    tmp_path: Path,
):
    (tmp_path / "infra").mkdir()
    (tmp_path / "infra" / "terraform.tfvars").write_text(
        'deployment_name = "alice" # who\n'
        "auto_terminate_hours = 0 # no limit\n"
        '# lifetime = "lasting"\n'
        'access_mode = "restricted"\n'
        'access_mode = "unrestricted"\n'
    )

    finished = _common(
        tmp_path,
        "for key in deployment_name auto_terminate_hours lifetime access_mode; do "
        'echo "$key=$(tfvars_value "$key")"; done',
    )

    assert finished.returncode == 0, finished.stderr
    assert finished.stdout.splitlines() == [
        "deployment_name=alice",
        "auto_terminate_hours=0",
        "lifetime=",
        "access_mode=unrestricted",
    ]


def test_save_setting_replaces_the_first_line_keeps_its_comment_and_drops_repeats(
    tmp_path: Path,
):
    tfvars = tmp_path / "infra" / "terraform.tfvars"
    tfvars.parent.mkdir()
    tfvars.write_text(
        'deployment_name = "alice"\n'
        'lifetime = "disposable" # chosen once\n'
        'lifetime = "lasting"\n'
    )

    finished = _common(
        tmp_path, "save_setting lifetime lasting; save_setting budget_amount 35"
    )

    assert finished.returncode == 0, finished.stderr
    assert tfvars.read_text() == (
        'deployment_name = "alice"\n'
        'lifetime = "lasting" # chosen once\n'
        'budget_amount = "35"\n'
    )
    assert list(tfvars.parent.iterdir()) == [tfvars]


@pytest.mark.parametrize(
    "remote",
    [
        "git@github.com:alice/groundline.git",
        "git@github.com:alice/groundline",
        "ssh://git@github.com/alice/groundline.git",
        "https://github.com/alice/groundline",
        "https://github.com/alice/groundline.git",
    ],
)
def test_the_server_clones_a_remote_over_https(remote: str):
    """The server clones without signing in, so an SSH remote, such as a fork,
    becomes its HTTPS address."""
    finished = subprocess.run(
        ["bash", "-c", 'source scripts/aws-common.sh && https_url "$1"', "_", remote],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    )

    assert finished.stdout.strip() == "https://github.com/alice/groundline.git"


WHAT_NEXT_END = "to remove what it leaves behind."
"""How the What next block ends (what_next in scripts/aws-common.sh)."""


def assert_ends_with_what_next(output: str) -> None:
    assert "\nWhat next\n" in output, output
    assert aws_fakes.flat(output).endswith(WHAT_NEXT_END), output[-300:]
    assert output.endswith("\n\n"), output[-300:]


def test_aws_project_ends_with_the_commands_to_choose_from(tmp_path: Path):
    world = aws_fakes.new_world()

    result = run(PROJECT, tmp_path, world, answer="\n")

    assert result.returncode == 0, result.output
    assert "\nWhat next\n" in result.output
    for command in ("make aws-deploy", "make aws-status", "make aws-destroy"):
        assert command in result.output
    assert result.output.endswith("\n\n")


def test_aws_login_shows_its_question_and_its_link(tmp_path: Path):
    question = (
        "\nProfile test is already configured to use session "
        "arn:aws:signin:eu-north-1:123456789012:session/a. Do you want to "
        "overwrite it to use arn:aws:signin:eu-north-1:123456789012:session/b "
        "instead? (y/n): "
    )
    world = aws_fakes.new_world(login_question=question)

    # Choose another project: don't keep this one, Enter once signed in, Enter
    # keeps the Region, Enter opens the browser, then y answers aws login.
    result = run(PROJECT, tmp_path, world, answer="n\n\n\n\ny\n")

    assert result.returncode == 0, result.output
    assert result.world["login_answer"] == "y"
    # aws login's question is shown while it waits, with no newline after it.
    assert f"  {question.strip()}" in result.output
    assert (
        f"  If the browser didn't open, use this link:\n  {aws_fakes.LOGIN_LINK}\n"
    ) in result.output
    # Not its own words around the link, the session it saved or its tip.
    for left_out in ("Attempting to open", "--remote", "Updated profile", "--profile"):
        assert left_out not in result.output


@pytest.mark.parametrize("script", [STATUS, RESET_DEADLINE])
def test_commands_that_leave_the_server_running_end_with_what_next(
    script: Path, tmp_path: Path
):
    in_two_hours = str(int(time.time()) + 2 * 3600)

    result = run(script, tmp_path, deadline_world("running", in_two_hours))

    assert result.returncode == 0, result.output
    assert_ends_with_what_next(result.output)


def test_a_passing_smoke_test_ends_with_what_next(app: FakeApp, tmp_path: Path):
    result = run(SMOKE_TEST, tmp_path, smoke_world(app))

    assert result.returncode == 0, result.output
    assert_ends_with_what_next(result.output)
    # Each check says what it confirms.
    assert "ok: the server answers (GET /health returned 200)" in result.output
    assert "ok: an unknown API key is turned away (401)" in result.output
    assert (
        "the test API key passes authentication through PostgreSQL; missing fields "
        "return 422" in aws_fakes.flat(result.output)
    )
    assert "ok: all checks passed. Model calls were not tested." in result.output


@pytest.mark.parametrize(
    ("script", "world", "args", "answer"),
    [
        pytest.param(
            STATUS, deadline_world("terminated", "0"), (), "", id="status-fails"
        ),
        pytest.param(
            RESET_DEADLINE,
            deadline_world("running", "0"),
            ("9",),
            "",
            id="reset-deadline-refuses",
        ),
        pytest.param(
            DESTROY,
            aws_fakes.new_world(
                outputs=DESTROY_OUTPUTS, existing={INSTANCE: "terminated"}
            ),
            (),
            "1\n",
            id="destroy-succeeds",
        ),
        pytest.param(
            DESTROY,
            aws_fakes.new_world(outputs=DESTROY_OUTPUTS),
            (),
            "3\n",
            id="destroy-canceled",
        ),
        pytest.param(
            DESTROY,
            aws_fakes.new_world(outputs=DESTROY_OUTPUTS),
            (),
            "",
            id="destroy-gets-no-answer",
        ),
    ],
)
def test_every_run_ends_with_a_blank_line(
    script: Path,
    world: dict[str, Any],
    args: tuple[str, ...],
    answer: str,
    tmp_path: Path,
):
    result = run(script, tmp_path, world, *args, answer=answer)

    assert result.output.endswith("\n\n"), result.output[-300:]


OTHER_NOTICE = f"You also have a test deployment in account {OTHER_ACCOUNT}."


@pytest.mark.parametrize(
    "world",
    [
        pytest.param(
            deadline_world("terminated", "0", other_deployments=[OTHER_ACCOUNT]),
            id="server-terminated",
        ),
        pytest.param(
            aws_fakes.new_world(other_deployments=[OTHER_ACCOUNT]),
            id="nothing-deployed",
        ),
    ],
)
def test_a_failing_status_names_the_other_deployment_and_ends_with_a_blank_line(
    world: dict[str, Any], tmp_path: Path
):
    result = run(STATUS, tmp_path, world)

    assert result.returncode != 0, result.output
    assert aws_fakes.flat(result.output).count(OTHER_NOTICE) == 1, result.output[-300:]
    assert result.output.endswith("\n\n"), result.output[-300:]


def test_a_terminated_server_names_the_other_deployment_before_the_verdict(
    tmp_path: Path,
):
    world = deadline_world("terminated", "0", other_deployments=[OTHER_ACCOUNT])

    output = aws_fakes.flat(run(STATUS, tmp_path, world).output)

    assert OTHER_NOTICE in output and "Needs attention: see above." in output, output
    assert output.index(OTHER_NOTICE) < output.index("Needs attention"), output


@pytest.mark.parametrize(
    "mode,url",
    [
        ("restricted", "http://1.1.1.1:8001"),
        ("unrestricted", "https://example.com"),
        ("restricted", "https://2.2.2.2"),
        ("unrestricted", "https://1.1.1.1/"),
    ],
)
def test_smoke_rejects_mode_url_mismatch_before_requests(
    tmp_path: Path, mode: str, url: str
):
    world = aws_fakes.new_world(
        outputs={
            "instance_id": INSTANCE,
            "app_url": url,
            "access_mode": mode,
            "allowed_cidr": "203.0.113.7/32" if mode == "restricted" else "0.0.0.0/0",
            "public_ip": "1.1.1.1",
        }
    )
    result = run(SMOKE_TEST, tmp_path, world)
    assert result.returncode != 0, result.output
    assert "invalid HTTPS endpoint in Terraform state" in result.output
    assert "HTTPS check failed:" in result.output
    assert not result.sent_commands()


def test_failed_key_cleanup_makes_the_smoke_test_fail(app: FakeApp, tmp_path: Path):
    world = smoke_world(app)
    world["ssm_replies"][1]["status"] = "Failed"
    result = run(SMOKE_TEST, tmp_path, world)
    assert result.returncode != 0
    assert "couldn't revoke" in result.output
    assert "all checks passed" not in result.output
    assert KEY not in result.output


def test_restricted_health_403_fails_promptly_without_creating_a_key(
    app: FakeApp, tmp_path: Path
):
    app.health_status = 403
    started = time.monotonic()
    result = run(SMOKE_TEST, tmp_path, smoke_world(app))
    assert result.returncode != 0
    assert "restricted HTTPS denied this source IP (403)" in result.output
    assert "make aws-deploy" in result.output
    assert "Waiting for the server" not in result.output
    assert not result.sent_commands()
    assert time.monotonic() - started < 15


@pytest.mark.parametrize("mode", ["tester_http", "public_http"])
def test_smoke_rejects_unsupported_deployed_mode(tmp_path: Path, mode: str):
    world = aws_fakes.new_world(
        outputs={
            "instance_id": INSTANCE,
            "app_url": "https://1.1.1.1",
            "access_mode": mode,
        }
    )
    result = run(SMOKE_TEST, tmp_path, world)
    assert result.returncode != 0
    assert "unsupported deployed access mode" in result.output
    assert not result.sent_commands()


@pytest.mark.parametrize("saved_mode", [None, "tester_http", "https"])
def test_destroy_uses_unrestricted_validation_without_a_tester_placeholder(
    tmp_path: Path, saved_mode: str | None
):
    saved = f'access_mode = "{saved_mode}"\n' if saved_mode else ""
    world = aws_fakes.new_world(saved_settings=saved, data_outputs={})
    result = run(DESTROY, tmp_path, world)
    assert result.returncode == 0, result.output
    plan = next(
        call
        for call in result.world["calls"]
        if "plan" in call and "-chdir=infra" in call
    )
    assert "access_mode=unrestricted" in plan
    assert not any(str(arg).startswith("tester_cidr=") for arg in plan)
