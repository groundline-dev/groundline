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
    load_evaluator_config,
)
from groundline_core._evaluators.builtin import default_registry
from groundline_core._settings import read_evaluation_settings
from groundline_core.profiles import load_builtin_profile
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
        {"step": "check", "technique": "check.llm_batch"},
        {"step": "commissions_check", "technique": "commissions_check.llm_quick"},
    ],
    ids=["omission step", "commission step"],
)
def test_a_configuration_using_an_old_step_name_is_rejected(step: dict[str, str]):
    config = EvaluatorConfig(name="old", stages=[StageConfig.model_validate(step)])

    with pytest.raises(EvaluatorConfigError, match="unknown technique"):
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


NEW_STEPS = {
    "extract_facts",
    "rank_facts",
    "assess_coverage",
    "refute_omissions",
    "aggregate_coverage",
    "decide_flag",
    "extract_claims",
    "assess_support",
    "refute_commissions",
}

NEW_TECHNIQUES = {
    "extract_facts.standard",
    "rank_facts.standard",
    "assess_coverage.standard",
    "refute_omissions.standard",
    "aggregate_coverage.standard",
    "decide_flag.omissions",
    "extract_claims.standard",
    "assess_support.list_unsupported",
    "assess_support.judge_each_claim",
    "refute_commissions.critical_only",
    "refute_commissions.all_flagged",
    "decide_flag.commissions",
}

OLD_TECHNIQUES = [
    ("extract", "extract.llm"),
    ("rank", "rank.llm"),
    ("assess_coverage", "assess_coverage.llm_batch"),
    ("refute", "refute.llm"),
    ("score", "score.basic"),
    ("flagging", "flagging.critical_max"),
    ("commissions_claims", "commissions_claims.llm"),
    ("assess_support", "assess_support.llm_quick"),
    ("assess_support", "assess_support.llm_support"),
    ("commissions_refute", "commissions_refute.llm"),
    ("commissions_refute", "commissions_refute.llm_flagged"),
    ("flagging", "flagging.critical_unsupported_max"),
]

OLD_PROMPTS = [
    ("extract_facts", "extract_facts.standard", "extract_coarse_v1"),
    ("rank_facts", "rank_facts.standard", "rank_v1"),
    ("assess_coverage", "assess_coverage.standard", "check_batch_v1"),
    ("refute_omissions", "refute_omissions.standard", "refute_v1"),
    ("extract_claims", "extract_claims.standard", "note_claims_v1"),
    ("assess_support", "assess_support.list_unsupported", "quick_check_v1"),
    ("assess_support", "assess_support.judge_each_claim", "support_check_lean_v1"),
    ("refute_commissions", "refute_commissions.critical_only", "support_refute_v1"),
]


def test_the_built_in_steps_are_the_agreed_ones():
    assert set(default_registry().steps()) == NEW_STEPS


def test_the_built_in_techniques_are_the_agreed_ones():
    assert set(default_registry().techniques()) == NEW_TECHNIQUES


@pytest.mark.parametrize(("step", "technique"), OLD_TECHNIQUES)
def test_a_configuration_using_an_old_technique_name_is_rejected(
    step: str, technique: str
):
    config = EvaluatorConfig(
        name="old", stages=[StageConfig(step=step, technique=technique)]
    )

    with pytest.raises(EvaluatorConfigError, match="unknown technique"):
        build_pipeline(config, default_registry())


def test_a_configuration_file_using_the_old_implementation_key_is_rejected(
    tmp_path: Path,
):
    path = tmp_path / "old.yaml"
    path.write_text(
        "name: old\n"
        "stages:\n"
        "  - step: extract_facts\n"
        "    implementation: extract_facts.standard\n"
    )

    with pytest.raises(EvaluatorConfigError) as error:
        load_evaluator_config(path)

    problems = "\n".join(error.value.problems)
    assert "implementation" in problems
    assert "Extra inputs are not permitted" in problems


@pytest.mark.parametrize(("step", "technique", "old_prompt"), OLD_PROMPTS)
def test_a_configuration_asking_for_an_old_prompt_name_is_rejected(
    step: str, technique: str, old_prompt: str
):
    stage = StageConfig(step=step, technique=technique, settings={"prompt": old_prompt})
    config = EvaluatorConfig(name="old", stages=[stage])

    with pytest.raises(EvaluatorConfigError) as error:
        build_pipeline(config, default_registry(), load_builtin_profile("clinical"))

    assert (
        f"uses text '{old_prompt}', which profile 'clinical' doesn't have"
        in "\n".join(error.value.problems)
    )
