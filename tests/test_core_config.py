from typing import Any

import pytest
from pydantic import ValidationError

from groundline_core._core import (
    EvaluatorConfig,
    EvaluatorConfigError,
    StageConfig,
    build_pipeline,
)
from tests.core_fakes import Join, make_registry


def config(*stages: dict[str, Any]) -> EvaluatorConfig:
    return EvaluatorConfig(name="test", stages=[StageConfig(**s) for s in stages])


UPPER = {"step": "upper", "implementation": "upper.basic"}
JOIN = {"step": "join", "implementation": "join.basic"}


def problems(evaluator_config: EvaluatorConfig) -> list[str]:
    with pytest.raises(EvaluatorConfigError) as error:
        build_pipeline(evaluator_config, make_registry())
    return error.value.problems


def test_builds_a_valid_pipeline_with_its_settings():
    pipeline = build_pipeline(
        config(UPPER, {**JOIN, "settings": {"sep": " / "}}), make_registry()
    )

    assert [s.step for s in pipeline.stages] == ["upper", "join"]
    join = pipeline.stages[1].implementation
    assert isinstance(join, Join)
    assert join.sep == " / "


def test_settings_default_when_not_given():
    pipeline = build_pipeline(config(UPPER, JOIN), make_registry())

    join = pipeline.stages[1].implementation
    assert isinstance(join, Join)
    assert join.sep == "+"


def test_rejects_an_unknown_implementation():
    assert problems(config({"step": "upper", "implementation": "upper.nope"})) == [
        "stage 1 (upper): unknown implementation 'upper.nope'"
    ]


def test_rejects_an_implementation_of_a_different_step():
    assert problems(config({"step": "upper", "implementation": "join.basic"})) == [
        "stage 1 (upper): 'join.basic' implements step 'join', not 'upper'"
    ]


def test_rejects_a_step_used_twice():
    assert problems(config(UPPER, UPPER)) == [
        "stage 2 (upper): step 'upper' appears more than once"
    ]


def test_rejects_invalid_and_unknown_settings():
    found = problems(config(UPPER, {**JOIN, "settings": {"sep": 3, "color": "red"}}))

    assert found == [
        "stage 2 (join): setting 'sep': Input should be a valid string",
        "stage 2 (join): setting 'color': Extra inputs are not permitted",
    ]


def test_rejects_reading_a_step_that_is_missing_or_comes_later():
    assert problems(config(JOIN)) == [
        "stage 1 (join): reads 'upper', which must come earlier in the pipeline"
    ]
    assert problems(config(JOIN, UPPER)) == [
        "stage 1 (join): reads 'upper', which must come earlier in the pipeline"
    ]


def test_rejects_a_stage_after_an_implementation_it_does_not_work_with():
    polish = {"step": "polish", "implementation": "polish.basic_only"}
    sneaky_join = {"step": "join", "implementation": "join.sneaky"}

    assert problems(config(UPPER, sneaky_join, polish)) == [
        "stage 3 (polish): 'polish.basic_only' needs join to be 'join.basic', "
        "not 'join.sneaky'"
    ]
    assert build_pipeline(config(UPPER, JOIN, polish), make_registry())


def test_rejects_switching_off_a_stage_that_cannot_be_switched_off():
    assert problems(config({**UPPER, "enabled": False})) == [
        "stage 1 (upper): 'upper.basic' can't be switched off"
    ]


def test_reports_every_problem_at_once():
    found = problems(
        config({"step": "upper", "implementation": "upper.nope"}, JOIN, JOIN)
    )

    assert len(found) == 2
    assert "unknown implementation" in found[0]
    assert "appears more than once" in found[1]


def test_config_rejects_unknown_fields():
    with pytest.raises(ValidationError):
        EvaluatorConfig.model_validate({"name": "x", "stages": [], "color": "red"})
    with pytest.raises(ValidationError):
        StageConfig.model_validate({**UPPER, "enable": False})
