import json
import re
import shutil
from collections.abc import Callable
from pathlib import Path

import pytest
from typer.testing import CliRunner, Result

from groundline_core import cli
from tests.commissions_helpers import (
    DOSE,
    DOSE_ISSUE,
    DOSE_SOURCE,
    EXAM,
    EXAM_ISSUE,
    ISSUES,
    SKIING_SUPPORTED,
    SUMMARY,
    Script,
    issue,
    issues_reply,
    lean_script,
    support_reply,
    verdict_entry,
    verdicts_reply,
)
from tests.fakes import FakeClient
from tests.omission_helpers import SOURCE

runner = CliRunner()


@pytest.fixture
def files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("GROUNDLINE_CACHE_DIR", str(tmp_path / "cache"))
    (tmp_path / "transcript.txt").write_text(SOURCE)
    (tmp_path / "note.txt").write_text(SUMMARY)
    return tmp_path / "transcript.txt", tmp_path / "note.txt"


def use_client(
    monkeypatch: pytest.MonkeyPatch, script: Callable[[str], str] | None
) -> None:
    monkeypatch.setattr(
        cli, "make_client", lambda: FakeClient(script) if script else None
    )


@pytest.fixture
def no_calls(monkeypatch: pytest.MonkeyPatch) -> FakeClient:
    """A fake model with no replies; its `requests` shows any call that was made."""
    client = FakeClient([])
    monkeypatch.setattr(cli, "make_client", lambda: client)
    return client


def commissions(files: tuple[Path, Path], *args: str) -> Result:
    return runner.invoke(cli.app, ["commissions", str(files[0]), str(files[1]), *args])


def test_reports_a_flagged_summary_and_exits_with_1(
    files: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
):
    use_client(monkeypatch, Script(assess_support=ISSUES))

    result = commissions(files)

    assert result.exit_code == 1, result.output
    out = result.stdout
    assert "Commission detection  transcript.txt · note.txt" in out
    assert (
        "commission_quick · clinical profile (matches built-in commission_quick)" in out
    )
    assert (
        "FLAGGED (highest critical confidence 0.95 ≥ threshold for flagging 0.85)"
        in out
    )
    assert (
        "Commission score      0.1667 (higher is better; below 0.5 is flagged)" in out
    )
    assert "severity    verdict       confidence  claim" in out
    assert f"critical    contradicted  0.95        {DOSE}" in out
    assert f'source: "{DOSE_SOURCE}"' in out
    assert f"supporting  unsupported   0.70        {EXAM}" in out
    assert "1 calls" in out


def test_commissions_are_listed_by_severity_then_confidence(
    files: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
):
    # The check lists the supporting commission first; the report still leads with the
    # critical one.
    use_client(monkeypatch, Script(assess_support=issues_reply(EXAM_ISSUE, DOSE_ISSUE)))

    result = commissions(files)

    assert result.stdout.index(DOSE) < result.stdout.index(EXAM)


def test_a_quote_not_found_in_the_source_is_shown_and_marked(
    files: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
):
    made_up = issue(DOSE, "contradicted", 95, "critical", "the doctor said 400 mg")
    use_client(monkeypatch, Script(assess_support=issues_reply(made_up)))

    result = commissions(files)

    assert (
        'source: "the doctor said 400 mg" (not found word for word in the source)'
        in result.stdout
    )


def test_a_contradicted_claim_with_no_quoted_passage_says_so(
    files: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
):
    bare = issue(DOSE, "contradicted", 95, "critical", None)
    use_client(monkeypatch, Script(assess_support=issues_reply(bare)))

    result = commissions(files)

    assert "source: no passage quoted" in result.stdout


def test_a_verified_quote_has_no_marker(
    files: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
):
    use_client(monkeypatch, Script(assess_support=ISSUES))

    result = commissions(files)

    assert "not found word for word" not in result.stdout
    assert "no passage quoted" not in result.stdout


def test_only_a_contradicted_claim_shows_a_source_line(
    files: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
):
    use_client(monkeypatch, Script(assess_support=ISSUES))

    result = commissions(files)

    assert result.stdout.count("source:") == 1


def test_a_summary_that_is_not_flagged_exits_with_0(
    files: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
):
    use_client(monkeypatch, Script(assess_support=issues_reply(EXAM_ISSUE)))

    result = commissions(files)

    assert result.exit_code == 0, result.output
    assert (
        "NOT FLAGGED (highest critical confidence 0.00 < threshold for flagging 0.85)"
        in result.stdout
    )
    assert f"supporting  unsupported   0.70        {EXAM}" in result.stdout


def test_a_summary_with_no_issues_says_none(
    files: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
):
    use_client(monkeypatch, Script(assess_support=issues_reply()))

    result = commissions(files)

    assert result.exit_code == 0
    assert "Not supported by the source (severity order):\n  none" in result.stdout


def test_the_cost_is_priced_for_haiku(
    files: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
):
    use_client(monkeypatch, Script(assess_support=ISSUES))

    result = commissions(files)

    assert "no price for" not in result.stdout
    # A Haiku call this small costs a hundredth of a cent, which must not read as free.
    assert "Cost                  $0.0001 · 1 calls" in result.stdout


def test_threshold_is_no_longer_an_option(
    files: tuple[Path, Path], no_calls: FakeClient
):
    result = commissions(files, "--threshold", "default")

    assert result.exit_code == 2
    assert "No such option" in result.stderr
    assert no_calls.requests == []


def test_a_missing_key_exits_with_2_and_a_clear_message(
    files: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
):
    use_client(monkeypatch, None)  # use the real Anthropic client
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)

    result = commissions(files)

    assert result.exit_code == 2
    assert result.stderr.startswith("error: ANTHROPIC_API_KEY is not set.")
    assert "Needed by: assess_support (claude-haiku-5-5)" in result.stderr
    assert "copy .env.example to .env" in result.stderr
    assert "Traceback" not in result.output


def test_an_unusable_reply_exits_with_2(
    files: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
):
    use_client(monkeypatch, Script(assess_support="not json"))

    result = commissions(files)

    assert result.exit_code == 2
    assert result.stderr.startswith("error: stage 'assess_support' failed")
    assert "Recorded cost before stopping: $0.0001 · 2 calls · " in result.stderr


def test_a_missing_input_file_exits_with_2(
    files: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
):
    use_client(monkeypatch, Script(assess_support=ISSUES))

    result = runner.invoke(cli.app, ["commissions", "nope.txt", str(files[1])])

    assert result.exit_code == 2


def test_json_writes_the_full_result(
    files: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
):
    use_client(monkeypatch, Script(assess_support=ISSUES))
    out_path = files[0].parent / "result.json"

    commissions(files, "--json", str(out_path))

    data = json.loads(out_path.read_text())
    assert data["flagged"] is True
    assert data["matching_builtin_evaluator"] == "commission_quick"
    assert data["outputs"]["decide_flag"]["highest_critical_confidence"] == 0.95
    assert [i["quote"] for i in data["outputs"]["assess_support"]["commissions"]] == [
        DOSE,
        EXAM,
    ]
    assert [c["step"] for c in data["calls"]] == ["assess_support"]
    assert data["stages"]["refute_commissions"]["status"] == "disabled"
    assert data["usage"]["calls"] == 1


def test_cache_warns_and_makes_reruns_free(
    files: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
):
    use_client(monkeypatch, Script(assess_support=ISSUES))
    first = commissions(files, "--cache")
    second = commissions(files, "--cache")

    assert "caching is on" in first.stderr
    assert "don't use it with sensitive data" in first.stderr
    assert "1 calls (1 cached)" in second.stdout
    assert "$0.00" in second.stdout


def test_without_cache_nothing_is_written(
    files: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
):
    use_client(monkeypatch, Script(assess_support=ISSUES))

    result = commissions(files)

    assert "caching" not in result.stderr
    assert not (files[0].parent / "cache").exists()


def config_text() -> str:
    return (
        Path(cli.__file__).parent / "builtin_configs" / "commission_quick.yaml"
    ).read_text()


def test_a_custom_config_is_not_the_matching_builtin_evaluator(
    files: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
):
    use_client(monkeypatch, Script(assess_support=ISSUES))
    custom = files[0].parent / "mine.yaml"
    custom.write_text(
        config_text()
        .replace("name: commission_quick", "name: mine")
        .replace(
            "effort: medium, max_tokens: 16000, "
            "prompt: assess_support_list_unsupported_v1",
            "effort: high, max_tokens: 16000, "
            "prompt: assess_support_list_unsupported_v1",
        )
    )

    result = commissions(files, "--config", str(custom))

    assert "mine · clinical profile (matches no built-in evaluator)" in result.stdout
    assert (
        "Warning               the decide_flag step's threshold_for_flagging "
        "was calibrated" in result.stdout
    )


def test_refute_can_be_switched_on_in_a_custom_config(
    files: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
):
    script = Script(
        assess_support=ISSUES,
        refute_commissions=support_reply(
            ("q1", True, "take motrin 600 mg every 6 hours")
        ),
    )
    use_client(monkeypatch, script)
    custom = files[0].parent / "refuting.yaml"
    custom.write_text(
        config_text()
        .replace("name: commission_quick", "name: refuting")
        .replace("    enabled: false\n", "")
    )

    result = commissions(files, "--config", str(custom))

    assert result.exit_code == 0, result.output
    assert "NOT FLAGGED" in result.stdout
    assert "Cleared by refute" in result.stdout
    assert f"supporting  unsupported   0.70        {EXAM}" in result.stdout
    assert DOSE not in result.stdout


def test_the_report_says_nothing_about_refute_when_it_is_off(
    files: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
):
    use_client(monkeypatch, Script(assess_support=ISSUES))

    result = commissions(files)

    assert "Cleared by refute" not in result.stdout


def test_a_config_that_is_not_a_complete_detection_exits_with_2(
    files: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
):
    use_client(monkeypatch, Script(assess_support=ISSUES))
    custom = files[0].parent / "short.yaml"
    custom.write_text(
        "name: short\nprofile: clinical\nstages:\n"
        "  - {step: assess_support, technique: assess_support.list_unsupported}\n"
    )

    result = commissions(files, "--config", str(custom))

    assert result.exit_code == 2
    assert "doesn't make a complete detection" in result.stderr
    assert "refute_commissions (commissions)" in result.stderr


def test_a_config_that_is_not_a_commission_detection_exits_with_2(
    files: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
):
    use_client(monkeypatch, Script(assess_support=ISSUES))
    omission = Path(cli.__file__).parent / "builtin_configs" / "omission_all_opus.yaml"

    result = commissions(files, "--config", str(omission))

    assert result.exit_code == 2
    assert "performs omission detection" in result.stderr
    assert "run it with groundline-core omissions" in result.stderr


def test_help_lists_the_commissions_command():
    result = runner.invoke(cli.app, ["--help"])

    assert result.exit_code == 0
    assert "commissions" in result.stdout
    assert "omissions" in result.stdout


def test_an_unwritable_json_path_exits_with_2_not_1(
    files: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
):
    use_client(monkeypatch, Script(assess_support=ISSUES))
    out_path = files[0].parent / "no-such-folder" / "result.json"

    result = commissions(files, "--json", str(out_path))

    assert result.exit_code == 2
    assert result.stderr.startswith("error: couldn't write the JSON result")
    assert "Traceback" not in result.output


def test_an_unexpected_error_exits_with_2_not_1(
    files: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
):
    def broken(*args: object, **kwargs: object) -> None:
        raise KeyError("a bug")

    monkeypatch.setattr(cli, "evaluate_sync", broken)

    result = commissions(files)

    assert result.exit_code == 2
    assert result.stderr.startswith("error: unexpected KeyError\n")
    assert "Traceback" not in result.output


# --- choosing the evaluator ------------------------------------------------------

QUICK = "commission_quick"
LEAN = "commission_reverse_lean"


def test_the_lean_evaluator_runs_when_chosen_and_matches_a_built_in_evaluator(
    files: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
):
    use_client(monkeypatch, lean_script())

    result = commissions(files, "--evaluator", LEAN)

    assert result.exit_code == 1, result.output
    out = result.stdout
    assert f"{LEAN} · clinical profile (matches built-in {LEAN})" in out
    assert (
        "FLAGGED (highest critical confidence 0.95 ≥ threshold for flagging 0.80)"
        in out
    )
    assert f"critical    contradicted  0.95        {DOSE}" in out
    assert "3 calls" in out


def test_the_lean_evaluator_exits_with_0_when_nothing_is_flagged(
    files: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
):
    all_supported = verdicts_reply(
        SKIING_SUPPORTED, verdict_entry("c2"), verdict_entry("c3")
    )
    use_client(monkeypatch, lean_script(verdicts=all_supported))

    result = commissions(files, "--evaluator", LEAN)

    assert result.exit_code == 0, result.output
    assert (
        "NOT FLAGGED (highest critical confidence 0.00 < threshold for flagging 0.80)"
        in result.stdout
    )


def test_the_quick_evaluator_can_be_chosen_by_name(
    files: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
):
    use_client(monkeypatch, Script(assess_support=ISSUES))

    result = commissions(files, "--evaluator", QUICK)

    assert result.exit_code == 1, result.output
    assert f"{QUICK} · clinical profile (matches built-in {QUICK})" in result.stdout
    assert "1 calls" in result.stdout


def test_json_names_the_chosen_evaluator(
    files: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
):
    use_client(monkeypatch, lean_script())
    out_path = files[0].parent / "result.json"

    commissions(files, "--evaluator", LEAN, "--json", str(out_path))

    data = json.loads(out_path.read_text())
    assert data["evaluator"] == LEAN
    assert data["matching_builtin_evaluator"] == LEAN


@pytest.mark.parametrize("name", ["fast", "Commission_Quick", "omission_all_opus"])
def test_an_unknown_evaluator_exits_with_2_before_any_call(
    files: tuple[Path, Path], no_calls: FakeClient, name: str
):
    result = commissions(files, "--evaluator", name)

    assert result.exit_code == 2
    assert result.stderr == (
        f"error: unknown evaluator '{name}'. "
        "Use commission_quick or commission_reverse_lean.\n"
    )
    assert no_calls.requests == []


@pytest.mark.parametrize("name", [QUICK, LEAN, "fast"])
def test_evaluator_and_config_together_exit_with_2_before_any_call(
    files: tuple[Path, Path], no_calls: FakeClient, name: str
):
    custom = files[0].parent / "mine.yaml"
    custom.write_text(config_text().replace("name: commission_quick", "name: mine"))

    result = commissions(files, "--evaluator", name, "--config", str(custom))

    assert result.exit_code == 2
    assert result.stderr == (
        "error: use --evaluator or --config, not both: "
        "an evaluator configuration file replaces the built-in evaluator.\n"
    )
    assert no_calls.requests == []


def test_a_chosen_evaluator_with_a_changed_profile_matches_no_built_in_evaluator(
    files: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
):
    use_client(monkeypatch, lean_script())
    profile = files[0].parent / "clinical"
    shutil.copytree(Path(cli.__file__).parent / "profiles" / "clinical", profile)
    prompt = profile / "prompts" / "assess_support_judge_each_claim_v1.txt"
    prompt.write_text(prompt.read_text() + "\nBe brief.\n")

    result = commissions(files, "--evaluator", LEAN, "--profile", str(profile))

    assert result.exit_code == 1, result.output
    assert f"{LEAN} · clinical profile (matches no built-in evaluator)" in result.stdout


def test_help_lists_both_evaluators_and_the_default():
    result = runner.invoke(cli.app, ["commissions", "--help"])
    # Rich draws the help in a box, and colors it where it detects CI, so compare
    # the words without either.
    plain = re.sub(r"\x1b\[[0-9;]*m", "", result.stdout)
    words = " ".join(plain.replace("│", " ").split())

    assert result.exit_code == 0
    assert "--evaluator" in words
    assert f"{QUICK} (the default) or {LEAN}." in words
    assert "The lean evaluator isn't confirmed to its pre-registered standard" in words


def test_cli_reports_evaluation_deadline_with_exit_code_2(
    files: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
):
    import asyncio
    from typing import Any

    from groundline_core._core import ModelReply

    monkeypatch.setenv("GROUNDLINE_EVALUATION_TIMEOUT_SECONDS", "0.5")
    cancelled: list[bool] = []

    class HungClient:
        async def complete(self, prompt: str, **kwargs: Any) -> ModelReply:
            try:
                async with asyncio.timeout(3):
                    await asyncio.Event().wait()
            except TimeoutError:
                raise AssertionError("test watchdog fired") from None
            finally:
                cancelled.append(True)
            raise AssertionError("hung client returned")

    monkeypatch.setattr(cli, "make_client", lambda: HungClient())
    result = commissions(files)
    assert result.exit_code == 2
    assert cancelled == [True]
    assert "unexpected" not in result.output.lower()
    assert "test watchdog" not in result.output
    assert "AssertionError" not in result.output
    assert any(
        word in result.output.lower()
        for word in ("timed out", "time limit", "deadline", "timeout")
    )
