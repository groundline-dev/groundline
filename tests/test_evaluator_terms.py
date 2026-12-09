"""The old evaluator names stop working, with no alias, and the new ones take
their place: the environment variable, the CLI options, the step names a custom
configuration may use, and the report's Not verified row."""

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from groundline_core import cli
from groundline_core._core import (
    EvaluatorConfig,
    EvaluatorConfigError,
    StageConfig,
    build_pipeline,
)
from groundline_core._evaluators.builtin import default_registry
from groundline_core._settings import read_evaluation_settings
from tests.fakes import FakeClient
from tests.omission_helpers import SOURCE, SUMMARY, not_flagged_script

runner = CliRunner()


def test_the_evaluation_time_limit_is_read_from_its_new_variable(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("GROUNDLINE_EVALUATION_TIMEOUT_SECONDS", "37")

    assert read_evaluation_settings(None).evaluation_timeout_seconds == 37


def test_the_old_time_limit_variable_is_ignored(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("GROUNDLINE_EVALUATION_TIMEOUT_SECONDS", raising=False)
    monkeypatch.setenv("GROUNDLINE_CHECK_TIMEOUT_SECONDS", "37")

    assert read_evaluation_settings(None).evaluation_timeout_seconds == 120


@pytest.mark.parametrize(
    "old_option", [["--preset", "commission_quick"], ["--pipeline", "any.yaml"]]
)
def test_the_old_cli_options_are_rejected(
    old_option: list[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "source.txt").write_text(SOURCE)
    (tmp_path / "summary.txt").write_text(SUMMARY)
    (tmp_path / "any.yaml").write_text("name: any\n")
    monkeypatch.setattr(cli, "make_client", lambda: FakeClient([]))

    result = runner.invoke(
        cli.app, ["commissions", "source.txt", "summary.txt", *old_option]
    )

    assert result.exit_code == 2
    assert "No such option" in result.output


@pytest.mark.parametrize(
    "step",
    [
        {"step": "check", "implementation": "check.llm_batch"},
        {"step": "commissions_check", "implementation": "commissions_check.llm_quick"},
    ],
    ids=["omission step", "commission step"],
)
def test_a_configuration_using_an_old_step_name_is_rejected(step: dict[str, str]):
    config = EvaluatorConfig(name="old", stages=[StageConfig.model_validate(step)])

    with pytest.raises(EvaluatorConfigError, match="unknown implementation"):
        build_pipeline(config, default_registry())


def test_the_report_lists_what_could_not_be_verified_under_not_verified(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "source.txt").write_text(SOURCE)
    (tmp_path / "summary.txt").write_text(SUMMARY)
    script = not_flagged_script()
    coverage = json.loads(script.replies["assess_coverage"][0])
    coverage["facts"][1]["quote"] = "wording the summary never uses"
    script.replies["assess_coverage"] = [json.dumps(coverage)]
    monkeypatch.setattr(cli, "make_client", lambda: FakeClient(script))

    result = runner.invoke(cli.app, ["omissions", "source.txt", "summary.txt"])

    assert result.exit_code == 0, result.output
    assert "Not verified" in result.stdout
    assert "quote not found in summary: f1" in result.stdout
    assert "Checks " not in result.stdout
