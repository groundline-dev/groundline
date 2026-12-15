"""The JSON schema editors use to validate evaluator configurations."""

import json
from typing import Any

import pytest
import yaml
from jsonschema import Draft202012Validator

from groundline_core.builtin_configs import BUILTIN_DIR, builtin_evaluators
from groundline_core.builtin_configs.schema import SCHEMA_PATH, config_schema


def evaluator(name: str = "omission_all_opus") -> dict[str, Any]:
    return yaml.safe_load((BUILTIN_DIR / f"{name}.yaml").read_text())


def problems(config: dict[str, Any]) -> list[str]:
    validator = Draft202012Validator(config_schema())
    # The stubs leave one of iter_errors' overloads partly untyped.
    errors = validator.iter_errors(config)  # pyright: ignore[reportUnknownMemberType]
    return [error.message for error in errors]


def with_stage(step: str, **changes: Any) -> dict[str, Any]:
    config = evaluator()
    stage = next(s for s in config["stages"] if s["step"] == step)
    stage.update(changes)
    return config


def test_the_committed_schema_is_up_to_date():
    committed = json.loads(SCHEMA_PATH.read_text())

    assert committed == config_schema(), (
        "evaluator_config.schema.json is out of date: run "
        "`uv run python -m groundline_core.builtin_configs.schema`"
    )


def test_the_schema_is_valid_json_schema():
    Draft202012Validator.check_schema(config_schema())


@pytest.mark.parametrize("name", builtin_evaluators())
def test_every_built_in_evaluator_passes_and_points_editors_at_the_schema(name: str):
    path = BUILTIN_DIR / f"{name}.yaml"

    assert problems(evaluator(name)) == []
    assert path.read_text().splitlines()[0] == (
        "# yaml-language-server: $schema=evaluator_config.schema.json"
    )


def test_a_misspelled_setting_is_caught():
    config = with_stage(
        "assess_coverage", settings={"model": "claude-opus-5-5", "efort": "medium"}
    )

    assert any("'efort'" in p for p in problems(config))


def test_a_setting_value_is_checked_against_the_technique():
    config = with_stage("assess_coverage", settings={"effort": "extreme"})

    assert any("'extreme'" in p for p in problems(config))


def test_an_unknown_technique_is_caught():
    assert any(
        "'check.nope'" in p
        for p in problems(with_stage("assess_coverage", technique="check.nope"))
    )


def test_a_technique_must_match_its_step():
    config = with_stage("assess_coverage", technique="refute_omissions.standard")

    assert any("'refute_omissions'" in p for p in problems(config))


def test_only_stages_that_can_be_switched_off_may_be():
    assert problems(with_stage("refute_omissions", enabled=False)) == []
    assert problems(with_stage("assess_coverage", enabled=False)) != []


def test_unknown_fields_are_caught():
    assert problems({**evaluator(), "stagez": []}) != []
    assert problems(with_stage("assess_coverage", setings={})) != []


def test_the_old_implementation_key_is_caught():
    config = evaluator()
    config["stages"][0] = {
        ("implementation" if key == "technique" else key): value
        for key, value in config["stages"][0].items()
    }

    assert any("implementation" in problem for problem in problems(config))
