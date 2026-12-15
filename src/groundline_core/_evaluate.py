"""`evaluate`: the entry point for evaluating a summary against its source.

The CLI and the API both call it, so they behave the same.
Only where the Anthropic API key comes from differs: the CLI and the API also
read `.env`, and library callers name a `.env` file only if they want one.
"""

import asyncio
import logging
from typing import Literal

from pydantic import SecretStr

from groundline_core._clients import AnthropicClient
from groundline_core._core import (
    Cache,
    DomainProfile,
    EvaluatorConfig,
    Inputs,
    ModelClient,
    Pipeline,
    Registry,
    build_pipeline,
    pipeline_fingerprint,
    run_pipeline,
)
from groundline_core._core.deadline import evaluation_deadline, has_deadline, remaining
from groundline_core._core.errors import InvalidInputError, SetupError
from groundline_core._disclaimer import full_disclaimer
from groundline_core._evaluators.builtin import default_registry
from groundline_core._evaluators.models import DECIDE_FLAG_STEP, DecideFlagOutput
from groundline_core._findings import detects_of, findings_and_counts
from groundline_core._result import EvaluationResult, Flagging, Usage
from groundline_core._settings import (
    EnvFile,
    ModelSettings,
    anthropic_key,
    read_evaluation_settings,
)
from groundline_core.builtin_configs import builtin_evaluators, load_builtin_config
from groundline_core.profiles import load_builtin_profile

logger = logging.getLogger("groundline.evaluate")

DEFAULT_OMISSIONS_EVALUATOR = "omission_all_opus"
DEFAULT_COMMISSIONS_EVALUATOR = "commission_quick"

CommissionEvaluator = Literal["commission_quick", "commission_reverse_lean"]
"""The commission evaluators a caller can choose, in the API and the CLI."""


async def evaluate(
    source: str,
    summary: str,
    *,
    config: EvaluatorConfig | None = None,
    profile: DomainProfile | None = None,
    cache: Cache | None = None,
    client: ModelClient | None = None,
    registry: Registry | None = None,
    anthropic_api_key: str | SecretStr | None = None,
    env_file: EnvFile = None,
) -> EvaluationResult:
    """Evaluate one summary against its source, by default with the all-Opus
    omission evaluator.

    The configuration must make one complete detection: a `decide_flag` stage, plus
    the steps one kind of detection reads its findings from. Omission detection
    needs the `aggregate_coverage` and `rank_facts` steps (result `detects` is
    `omissions`);
    commission detection needs the `refute_commissions` step (`detects` is
    `commissions`). Each stage also needs the steps it reads. A configuration with
    the steps of both kinds, or of neither, is an `EvaluatorConfigError`, raised
    before the key is looked up or any model is called. A
    source or summary that isn't text, or is empty or only whitespace, is an
    `InvalidInputError`, raised before that.

    Every error groundline raises on purpose is a `GroundlineError`: a `SetupError`, an
    `InvalidInputError` or a `ModelFailureError`. Anything else, such as an
    exception from your own model client, comes out as it was raised.

    `profile` defaults to the built-in profile the configuration names. `client`
    defaults to an Anthropic client using `anthropic_api_key`, or else ANTHROPIC_API_KEY
    from the environment, or else from `env_file` if one is named: no `.env` is
    read otherwise. The configuration is checked and the key looked up before any model
    call, so mistakes cost nothing.

    Reuse an enclosing evaluation deadline. Otherwise read only the evaluation
    timeout (120 seconds by default), even with a supplied client.
    Provider configuration is loaded only when creating the default client.
    """
    if client is not None and anthropic_api_key is not None:
        raise SetupError("pass client or anthropic_api_key, not both")
    _validate_text("source", source)
    _validate_text("summary", summary)
    config = config or load_builtin_config(DEFAULT_OMISSIONS_EVALUATOR)
    detects = detects_of(config)
    seconds = (
        remaining()
        if has_deadline()
        else read_evaluation_settings(env_file).evaluation_timeout_seconds
    )
    with evaluation_deadline(seconds):
        registry = registry or default_registry()
        if profile is None and config.profile is not None:
            profile = load_builtin_profile(config.profile)
        pipeline = build_pipeline(config, registry, profile)
        matching, warnings = _compare_with_builtin_evaluators(pipeline)

        own_client = None
        needed_by = model_users(pipeline)
        if client is None and needed_by:
            key = anthropic_key(
                anthropic_api_key, env_file=env_file, needed_by=needed_by
            )
            client = own_client = AnthropicClient(
                key.value.get_secret_value(),
                key_name=key.name,
                key_path=key.path,
                env_file=env_file,
            )
        try:
            run = await run_pipeline(
                pipeline,
                Inputs(source=source, summary=summary),
                cache=cache,
                client=client,
            )
        finally:
            if own_client is not None:
                # Closing a provider connection is bounded even after the evaluation
                # expired. Cleanup errors must not replace its original failure.
                try:
                    async with asyncio.timeout(
                        ModelSettings.model_connect_timeout_seconds
                    ):
                        await own_client.close()
                except Exception as error:
                    logger.warning(
                        "model client cleanup failed (%s)", type(error).__name__
                    )

    flagging = run.output(DECIDE_FLAG_STEP, DecideFlagOutput)
    findings, counts = findings_and_counts(run, detects)
    return EvaluationResult(
        evaluator=config.name,
        profile=profile.name if profile else None,
        matching_builtin_evaluator=matching,
        detects=detects,
        flagged=flagging.flagged,
        score=flagging.score,
        findings=findings,
        counts=counts,
        flagging=Flagging(
            highest_critical_confidence=flagging.highest_critical_confidence,
            threshold_for_flagging=flagging.threshold_for_flagging,
        ),
        usage=Usage(
            calls=run.usage.calls,
            input_tokens=run.usage.input_tokens,
            output_tokens=run.usage.output_tokens,
            cost_usd=run.usage.cost_usd,
        ),
        run=run,
        warnings=warnings,
        disclaimer=full_disclaimer(profile),
    )


def evaluate_sync(
    source: str,
    summary: str,
    *,
    config: EvaluatorConfig | None = None,
    profile: DomainProfile | None = None,
    cache: Cache | None = None,
    client: ModelClient | None = None,
    registry: Registry | None = None,
    anthropic_api_key: str | SecretStr | None = None,
    env_file: EnvFile = None,
) -> EvaluationResult:
    """`evaluate` for code that isn't async, such as scripts."""
    return asyncio.run(
        evaluate(
            source,
            summary,
            config=config,
            profile=profile,
            cache=cache,
            client=client,
            registry=registry,
            anthropic_api_key=anthropic_api_key,
            env_file=env_file,
        )
    )


def _validate_text(name: str, value: object) -> None:
    """A source or summary must be text with something in it. The error names
    the argument, never its value."""
    if not isinstance(value, str):
        raise InvalidInputError(f"{name} must be text, not {type(value).__name__}")
    if not value or value.isspace():
        raise InvalidInputError(f"{name} is empty or only whitespace")


def model_users(pipeline: Pipeline) -> str:
    """Which stages call which models, e.g.
    "extract_facts, rank_facts (claude-opus-5-5)";
    empty if no enabled stage calls a model."""
    steps_by_model: dict[str, list[str]] = {}
    for stage in pipeline.stages:
        if stage.enabled:
            for model in stage.technique.models():
                steps_by_model.setdefault(model, []).append(stage.step)
    return "; ".join(
        f"{', '.join(steps)} ({model})" for model, steps in steps_by_model.items()
    )


def _compare_with_builtin_evaluators(
    pipeline: Pipeline,
) -> tuple[str | None, list[str]]:
    """Which built-in evaluator this pipeline matches exactly, if any; otherwise
    warnings for calibrated settings (like the threshold for flagging) copied from
    a built-in evaluator it differs from."""
    fingerprint = pipeline_fingerprint(pipeline)
    builtins = default_registry()  # built-in evaluators use only built-in stages
    builtin_pipelines: dict[str, Pipeline] = {}
    for name in builtin_evaluators():
        config = load_builtin_config(name)
        profile = load_builtin_profile(config.profile) if config.profile else None
        builtin_pipelines[name] = build_pipeline(config, builtins, profile)
        if pipeline_fingerprint(builtin_pipelines[name]) == fingerprint:
            return name, []

    warnings: list[str] = []
    for name, builtin in builtin_pipelines.items():
        builtin_stages = {s.technique.name: s for s in builtin.stages}
        for stage in pipeline.stages:
            technique = stage.technique
            match = builtin_stages.get(technique.name)
            if match is None:
                continue
            for setting in technique.calibrated_settings:
                if getattr(technique, setting) == getattr(match.technique, setting):
                    warnings.append(
                        f"the {stage.step} step's {setting} was calibrated for {name}, "
                        "and this pipeline differs from it, "
                        "so it hasn't been calibrated for it"
                    )
    return None, warnings
