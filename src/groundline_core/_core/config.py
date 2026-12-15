"""Evaluator configurations: an evaluator's pipeline described as data, and
checked before it runs.

A configuration can come from a built-in file, a custom file, or (later) the
pipeline-builder UI or the API. `build_pipeline` checks it against the registry
and reports every problem at once, so a UI can show them all together.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from pydantic.json_schema import models_json_schema

from groundline_core._core.cache import stable_hash
from groundline_core._core.errors import SetupError, redact_keys
from groundline_core._core.file_problems import file_problems, read_text
from groundline_core._core.profile import DomainProfile, Placeholders
from groundline_core._core.registry import Registry
from groundline_core._core.technique import Technique


class StageConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", use_attribute_docstrings=True)

    step: str
    """The step this stage fills, such as `extract_facts` or `assess_coverage`."""
    technique: str
    """How to do the step, such as `assess_coverage.standard`."""
    enabled: bool = True
    """Whether the stage runs. Only some stages can be switched off."""
    settings: dict[str, Any] = Field(default_factory=dict[str, Any])
    """The technique's settings, such as its model and prompt."""


class EvaluatorConfig(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        use_attribute_docstrings=True,
        title="groundline evaluator configuration",
    )

    name: str
    """The evaluator's name, such as `omission_all_opus`."""
    description: str = ""
    """What the evaluator is for."""
    profile: str | None = None
    """The domain profile this evaluator is meant for, such as `clinical`."""
    stages: list[StageConfig]
    """The stages, in order. A stage may only read steps that come before it."""


def evaluator_config_json_schema(registry: Registry) -> dict[str, Any]:
    """The JSON schema of an evaluator configuration, for editors and the
    pipeline-builder UI. Each stage's settings are checked against the model of the
    technique it names, which the plain `EvaluatorConfig` schema can't do.

    It can't check what depends on other files, such as whether a prompt exists
    in the profile; `build_pipeline` checks those before a run."""
    names = registry.techniques()
    techniques = [registry.technique(name) for name in names]
    refs, settings_defs = models_json_schema(
        [
            (technique, "validation")
            for technique in techniques
            if technique is not None
        ],
        ref_template="#/$defs/{model}",
    )

    schema = EvaluatorConfig.model_json_schema(ref_template="#/$defs/{model}")
    defs: dict[str, Any] = schema["$defs"]
    stage: dict[str, Any] = defs["StageConfig"]
    stage["properties"]["step"]["enum"] = registry.steps()
    stage["properties"]["technique"]["enum"] = names
    rules: list[dict[str, Any]] = []
    for name, technique in zip(names, techniques, strict=True):
        assert technique is not None
        then: dict[str, Any] = {
            "step": {"const": technique.step},
            "settings": refs[(technique, "validation")],
        }
        if not technique.can_disable:
            then["enabled"] = {"const": True}
        rules.append(
            {
                "if": {
                    "properties": {"technique": {"const": name}},
                    "required": ["technique"],
                },
                "then": {"properties": then},
            }
        )
    stage["allOf"] = rules

    for key, value in settings_defs.get("$defs", {}).items():
        if key in defs:
            raise ValueError(f"two schema definitions are both named '{key}'")
        defs[key] = value
    return schema


def load_evaluator_config(path: str | Path) -> EvaluatorConfig:
    """Load a configuration from a YAML or JSON file (JSON is valid YAML)."""
    path = Path(path)
    text = read_text(path, lambda problem: EvaluatorConfigError([problem], path=path))
    try:
        return EvaluatorConfig.model_validate(yaml.safe_load(text))
    except (yaml.YAMLError, ValidationError) as error:
        problems = [f"{path.name}: {problem}" for problem in file_problems(error)]
        raise EvaluatorConfigError(problems, path=path) from None


def with_settings(
    config: EvaluatorConfig, step: str, **settings: Any
) -> EvaluatorConfig:
    """A copy of `config` with some of one stage's settings changed, e.g.
    `with_settings(config, "assess_coverage", effort="high")`."""
    if not any(s.step == step for s in config.stages):
        raise ValueError(
            f"evaluator configuration '{config.name}' has no '{step}' stage"
        )
    stages = [
        s.model_copy(update={"settings": {**s.settings, **settings}})
        if s.step == step
        else s
        for s in config.stages
    ]
    return config.model_copy(update={"stages": stages})


@dataclass(frozen=True)
class PipelineStage:
    step: str
    technique: Technique
    enabled: bool
    output_type: type[BaseModel]
    texts: Mapping[str, str] = field(default_factory=dict[str, str])
    """The profile texts the technique declared, by name."""


@dataclass(frozen=True)
class Pipeline:
    """An evaluator configuration that has passed every check, ready to run."""

    name: str
    stages: tuple[PipelineStage, ...]
    profile: DomainProfile | None = None

    @property
    def placeholders(self) -> Placeholders:
        """Which placeholders in the profile's texts mean the source and summary."""
        return self.profile.placeholders if self.profile else Placeholders()


class EvaluatorConfigError(SetupError, ValueError):
    """The evaluator configuration can't be used: it doesn't make a complete
    detection, names an unknown evaluator, step or technique, or its file
    can't be read. Raised before any model is called. `path` is the
    configuration's file, if it came from one."""

    def __init__(self, problems: list[str], *, path: str | Path | None = None) -> None:
        super().__init__(
            "invalid evaluator configuration:\n"
            + "\n".join(f"- {p}" for p in problems),
            path=path,
        )
        self.problems = [redact_keys(problem) for problem in problems]
        """Every problem found, one per line of the message."""


def build_pipeline(
    config: EvaluatorConfig, registry: Registry, profile: DomainProfile | None = None
) -> Pipeline:
    """Check a configuration and build its techniques.

    Each step may appear once, and a stage may only read steps that come earlier
    in the list. That rule also rules out dependency cycles. A stage that works
    only with certain techniques of a step it reads says so in `works_with`.
    """
    problems: list[str] = []
    stages: list[PipelineStage] = []
    earlier: set[str] = set()
    chosen: dict[str, str] = {}  # the technique each earlier step uses

    for number, stage in enumerate(config.stages, 1):
        where = f"stage {number} ({stage.step})"
        if stage.step in earlier:
            problems.append(f"{where}: step '{stage.step}' appears more than once")
            continue
        earlier.add(stage.step)

        technique_type = registry.technique(stage.technique)
        if technique_type is None:
            problems.append(f"{where}: unknown technique '{stage.technique}'")
            continue
        if technique_type.step != stage.step:
            problems.append(
                f"{where}: '{stage.technique}' is a technique of step "
                f"'{technique_type.step}', not '{stage.step}'"
            )
            continue
        if not stage.enabled and not technique_type.can_disable:
            problems.append(f"{where}: '{stage.technique}' can't be switched off")
        for needed in technique_type.reads:
            if needed not in earlier or needed == stage.step:
                problems.append(
                    f"{where}: reads '{needed}', "
                    "which must come earlier in the pipeline"
                )
        for needed, usable in technique_type.works_with.items():
            used = chosen.get(needed)
            if used is not None and used not in usable:
                choices = " or ".join(f"'{name}'" for name in usable)
                problems.append(
                    f"{where}: '{stage.technique}' needs {needed} to be "
                    f"{choices}, not '{used}'"
                )
        chosen[stage.step] = stage.technique

        try:
            technique = technique_type.model_validate(stage.settings)
        except ValidationError as error:
            for e in error.errors():
                # A check across several settings has no single setting to name.
                setting = ".".join(str(part) for part in e["loc"])
                message = e["msg"].removeprefix("Value error, ")
                problems.append(
                    f"{where}: setting '{setting}': {message}"
                    if setting
                    else f"{where}: settings: {message}"
                )
            continue

        texts: dict[str, str] = {}
        for text in technique.profile_texts():
            if profile is None:
                problems.append(
                    f"{where}: uses text '{text}', so it needs a domain profile"
                )
            elif text not in profile.texts:
                problems.append(
                    f"{where}: uses text '{text}', "
                    f"which profile '{profile.name}' doesn't have"
                )
            else:
                texts[text] = profile.texts[text]

        stages.append(
            PipelineStage(
                step=stage.step,
                technique=technique,
                enabled=stage.enabled,
                output_type=registry.output_type(stage.step),
                texts=texts,
            )
        )

    if problems:
        raise EvaluatorConfigError(problems)
    return Pipeline(name=config.name, stages=tuple(stages), profile=profile)


def pipeline_fingerprint(pipeline: Pipeline) -> str:
    """Identifies what a pipeline does, so two pipelines can be compared.

    Covers each stage's technique, version, on/off state and settings, plus
    the profile texts the stages use and the profile's placeholders. Names aren't
    included: a renamed copy that does the same thing has the same fingerprint.
    """
    stages: list[dict[str, Any]] = []
    texts: dict[str, str] = {}
    for stage in pipeline.stages:
        technique = stage.technique
        settings = technique.model_dump(mode="json")
        stages.append(
            {
                "step": stage.step,
                "technique": technique.name,
                "version": technique.version,
                "enabled": stage.enabled,
                "settings": settings,
            }
        )
        texts.update(stage.texts)

    return stable_hash(
        {
            "stages": stages,
            "profile": None
            if pipeline.profile is None
            else {"placeholders": pipeline.placeholders.model_dump(), "texts": texts},
        }
    )
