import asyncio

import pytest

from groundline_core import (
    DEFAULT_COMMISSIONS_EVALUATOR,
    builtin_evaluators,
    evaluate,
    load_builtin_config,
)
from groundline_core._core import EvaluatorConfig, EvaluatorConfigError, with_settings
from groundline_core._evaluate import default_registry
from groundline_core._evaluators.models import DecideFlagOutput
from tests.commissions_helpers import (
    DOSE,
    EXAM,
    ISSUES,
    SUMMARY,
    Script,
    lean_script,
)
from tests.fakes import FakeClient
from tests.omission_helpers import SOURCE

CONFIG = load_builtin_config("commission_quick")


def evaluate_with(config: EvaluatorConfig = CONFIG):
    return asyncio.run(
        evaluate(
            SOURCE,
            SUMMARY,
            config=config,
            client=FakeClient(Script(assess_support=ISSUES)),
        )
    )


def test_the_quick_evaluator_is_built_in():
    assert "commission_quick" in builtin_evaluators()
    assert DEFAULT_COMMISSIONS_EVALUATOR == "commission_quick"
    assert CONFIG.profile == "clinical"
    assert [s.step for s in CONFIG.stages] == [
        "assess_support",
        "refute_commissions",
        "decide_flag",
    ]


def test_the_evaluator_switches_refute_off():
    refute = next(s for s in CONFIG.stages if s.step == "refute_commissions")

    assert refute.enabled is False


def test_the_registry_has_both_evaluators_and_one_shared_decide_flag_step():
    registry = default_registry()

    assert registry.steps().count("decide_flag") == 1
    assert registry.techniques("decide_flag") == [
        "decide_flag.omissions",
        "decide_flag.commissions",
    ]
    assert registry.techniques("extract_claims") == ["extract_claims.standard"]
    assert registry.techniques("assess_support") == [
        "assess_support.list_unsupported",
        "assess_support.judge_each_claim",
    ]
    assert registry.techniques("refute_commissions") == [
        "refute_commissions.critical_only",
        "refute_commissions.all_flagged",
    ]


def test_an_unchanged_run_is_the_matching_builtin_evaluator():
    result = evaluate_with()

    assert result.matching_builtin_evaluator == "commission_quick"
    assert result.warnings == []
    assert result.evaluator == "commission_quick"
    assert result.profile == "clinical"
    assert result.run.output("decide_flag", DecideFlagOutput).flagged is True


def test_the_result_reports_the_commission_evaluation_without_stage_outputs():
    result = evaluate_with()

    assert result.detects == "commissions"
    assert result.flagged is True
    assert result.score == pytest.approx(0.1667, abs=1e-4)
    assert result.flagging.model_dump() == {
        "highest_critical_confidence": 0.95,
        "threshold_for_flagging": 0.85,
    }
    assert result.counts is None
    assert [(f.type, f.verdict, f.statement) for f in result.findings] == [
        ("commission", "contradicted", DOSE),
        ("commission", "unsupported", EXAM),
    ]
    assert result.usage.calls == 1


def test_changing_the_threshold_for_flagging_is_not_the_matching_builtin_evaluator():
    config = with_settings(CONFIG, "decide_flag", threshold_for_flagging=0.9)

    assert evaluate_with(config).matching_builtin_evaluator is None


def test_changing_the_model_is_not_the_matching_builtin_evaluator():
    config = with_settings(CONFIG, "assess_support", effort="high")

    result = evaluate_with(config)

    assert result.matching_builtin_evaluator is None
    assert any(
        "the decide_flag step's threshold_for_flagging "
        "was calibrated for commission_quick" in w
        for w in result.warnings
    )


def test_the_commission_and_omission_evaluators_do_not_match_each_other():
    omission = load_builtin_config("omission_all_opus")
    assert evaluate_with().matching_builtin_evaluator != omission.name


def test_a_missing_key_is_reported_before_any_call(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pytest.TempPathFactory
):
    from groundline_core._settings import MissingAPIKeyError

    monkeypatch.chdir(str(tmp_path))
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)

    with pytest.raises(MissingAPIKeyError, match="assess_support"):
        asyncio.run(evaluate(SOURCE, SUMMARY, config=CONFIG))


@pytest.mark.parametrize("order", ["omissions first", "commissions first", "alone"])
def test_evaluators_can_be_registered_in_any_order_or_alone(order: str):
    from groundline_core._core import Registry
    from groundline_core._evaluators.commissions import register_commissions
    from groundline_core._evaluators.omissions import register_omissions

    registries = {
        "omissions first": [register_omissions, register_commissions],
        "commissions first": [register_commissions, register_omissions],
        "alone": [register_commissions],
    }[order]
    registry = Registry()
    for register in registries:
        register(registry)

    assert registry.steps().count("decide_flag") == 1
    assert "decide_flag.commissions" in registry.techniques("decide_flag")


# --- the lean evaluator -------------------------------------------------------------

LEAN_PRESET = load_builtin_config("commission_reverse_lean")


def evaluate_lean(config: EvaluatorConfig = LEAN_PRESET):
    client = FakeClient(lean_script())
    return asyncio.run(evaluate(SOURCE, SUMMARY, config=config, client=client))


def test_the_lean_evaluator_is_built_in_with_its_three_stages_and_flagging():
    assert "commission_reverse_lean" in builtin_evaluators()
    assert LEAN_PRESET.profile == "clinical"
    assert [(s.step, s.technique, s.enabled) for s in LEAN_PRESET.stages] == [
        ("extract_claims", "extract_claims.standard", True),
        ("assess_support", "assess_support.judge_each_claim", True),
        ("refute_commissions", "refute_commissions.all_flagged", True),
        ("decide_flag", "decide_flag.commissions", True),
    ]


def test_the_lean_evaluator_uses_only_opus():
    models = [s.settings["model"] for s in LEAN_PRESET.stages if "model" in s.settings]

    assert models == ["claude-opus-5-5"] * 3


def test_the_lean_evaluator_has_its_own_threshold_not_quicks():
    flagging = next(s for s in LEAN_PRESET.stages if s.step == "decide_flag")

    assert flagging.settings == {"threshold_for_flagging": 0.80}


def test_an_unchanged_lean_run_is_its_matching_builtin_evaluator():
    result = evaluate_lean()

    assert result.matching_builtin_evaluator == "commission_reverse_lean"
    assert result.warnings == []
    flagging = result.run.output("decide_flag", DecideFlagOutput)
    assert (
        flagging.highest_critical_confidence,
        flagging.threshold_for_flagging,
        flagging.flagged,
    ) == (0.95, 0.80, True)


def test_lean_refute_after_the_quick_evaluator_is_rejected_before_any_call():
    list_unsupported_stage = next(
        s for s in CONFIG.stages if s.step == "assess_support"
    )
    stages = [
        list_unsupported_stage if s.step == "assess_support" else s
        for s in LEAN_PRESET.stages
    ]
    config = LEAN_PRESET.model_copy(update={"name": "my_lean", "stages": stages})

    with pytest.raises(EvaluatorConfigError) as error:
        asyncio.run(evaluate(SOURCE, SUMMARY, config=config, client=FakeClient([])))

    assert error.value.problems == [
        "stage 3 (refute_commissions): 'refute_commissions.all_flagged' needs "
        "assess_support to be 'assess_support.judge_each_claim', not "
        "'assess_support.list_unsupported'"
    ]


def test_the_two_commission_evaluators_do_not_match_each_other():
    assert evaluate_lean().matching_builtin_evaluator != CONFIG.name
    assert evaluate_with().matching_builtin_evaluator != LEAN_PRESET.name
