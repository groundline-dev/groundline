"""Run a pipeline: each stage starts as soon as the stages it reads have finished.

Stages that don't depend on each other run at the same time. If any stage fails,
the others are canceled (so no further paid calls are made) and the run raises
the failure: a `ModelFailureError` naming the failed step, or whatever else the
stage raised, unchanged (ADR 0020).

With a cache, a stage whose cache key matches a stored entry isn't run: its
output and call records come from the cache. A stage's key covers its
technique, version and settings, the inputs it uses, and the keys of the
stages it reads. So changing a stage re-runs it and everything after it, never
anything before it.
"""

import asyncio
import time
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, ValidationError

from groundline_core._core.cache import Cache, stable_hash
from groundline_core._core.calls import CallRecord, Usage, summarize_usage
from groundline_core._core.config import Pipeline, PipelineStage
from groundline_core._core.deadline import raise_if_cancelling, remaining
from groundline_core._core.errors import ModelFailureError, ModelTimeoutError
from groundline_core._core.inputs import Inputs
from groundline_core._core.model_client import ModelClient
from groundline_core._core.technique import StageContext


@dataclass(frozen=True)
class StageRun:
    status: Literal["ran", "cached", "disabled"]
    seconds: float


@dataclass(frozen=True)
class RunResult:
    outputs: Mapping[str, BaseModel]
    stages: Mapping[str, StageRun]
    calls: tuple[CallRecord, ...]
    """Every model call, in pipeline order. Calls replayed from the cache are
    marked `cached`."""

    def output[T: BaseModel](self, step: str, kind: type[T]) -> T:
        """A step's output, checked to be of the expected type."""
        if step not in self.outputs:
            raise LookupError(f"the pipeline has no '{step}' stage")
        value = self.outputs[step]
        if not isinstance(value, kind):
            raise TypeError(
                f"output of '{step}' is {type(value).__name__}, not {kind.__name__}"
            )
        return value

    @property
    def usage(self) -> Usage:
        return summarize_usage(self.calls)


async def run_pipeline(
    pipeline: Pipeline,
    inputs: Inputs,
    *,
    cache: Cache | None = None,
    client: ModelClient | None = None,
) -> RunResult:
    """Run every stage. `client` is needed only if a stage calls a model."""
    outputs: dict[str, BaseModel] = {}
    runs: dict[str, StageRun] = {}
    calls: dict[str, list[CallRecord]] = {}
    keys: dict[str, str] = {}
    tasks: dict[str, asyncio.Task[None]] = {}
    contexts: dict[str, StageContext] = {}

    async def run_stage(stage: PipelineStage) -> None:
        technique = stage.technique
        for needed in technique.reads:
            await tasks[needed]  # validation guarantees it was created earlier

        if remaining() <= 0:
            raise ModelTimeoutError()

        ctx = StageContext(
            inputs=inputs,
            step=stage.step,
            uses=technique.uses,
            outputs={needed: outputs[needed] for needed in technique.reads},
            texts=stage.texts,
            placeholders=pipeline.placeholders,
            client=client,
        )
        contexts[stage.step] = ctx
        upstream = {needed: keys[needed] for needed in technique.reads}
        started = time.perf_counter()
        try:
            if not stage.enabled:
                # Switched off: cheap, so never cached, but it gets its own key
                # so that stages after it notice the difference.
                keys[stage.step] = stable_hash(
                    {"disabled": technique.name, "upstream": upstream}
                )
                output = _checked(stage, technique.passthrough(ctx))
                stage_calls, status = [], "disabled"
            else:
                key = keys[stage.step] = _cache_key(pipeline, stage, inputs, upstream)
                hit = _read_cache(cache, stage, key) if cache else None
                if hit is not None:
                    output, stage_calls = hit
                    status = "cached"
                else:
                    output = _checked(stage, await technique.run(ctx))
                    stage_calls, status = ctx.calls, "ran"
                    if cache:
                        cache.put(
                            stage.step,
                            key,
                            {
                                "output": output.model_dump(mode="json"),
                                "calls": [c.model_dump() for c in stage_calls],
                            },
                        )
        except ModelFailureError as error:
            error.step = error.step or stage.step
            raise

        outputs[stage.step] = output
        calls[stage.step] = stage_calls
        runs[stage.step] = StageRun(
            status=status, seconds=round(time.perf_counter() - started, 3)
        )

    boundary = asyncio.timeout(remaining())
    try:
        async with boundary:
            async with asyncio.TaskGroup() as group:
                for stage in pipeline.stages:
                    tasks[stage.step] = group.create_task(run_stage(stage))
    except TimeoutError:
        if not boundary.expired():
            raise
        error = ModelTimeoutError()
        error.calls = tuple(call for ctx in contexts.values() for call in ctx.calls)
        raise error from None
    except ExceptionGroup as failed:
        if boundary.expired():
            error = ModelTimeoutError()
            error.calls = tuple(call for ctx in contexts.values() for call in ctx.calls)
            raise error from None
        raise_if_cancelling()
        # Report the first failure; the other stages were canceled because of it.
        # Keep its original cause, and hide the task group's wrapper.
        first = failed.exceptions[0]
        if isinstance(first, ModelFailureError):
            # Every live call the run made, including those of stages canceled
            # because of this failure, so its cost can still be reported.
            first.calls = tuple(
                call
                for stage in pipeline.stages
                if stage.step in contexts
                for call in contexts[stage.step].calls
            )
        raise first from first.__cause__

    return RunResult(
        outputs=outputs,
        stages=runs,
        calls=tuple(c for stage in pipeline.stages for c in calls[stage.step]),
    )


def _checked(stage: PipelineStage, output: BaseModel) -> BaseModel:
    """Every technique of a step must return that step's output type."""
    if not isinstance(output, stage.output_type):
        raise TypeError(
            f"stage '{stage.step}': {stage.technique.name} returned "
            f"{type(output).__name__}, expected {stage.output_type.__name__}"
        )
    return output


def _cache_key(
    pipeline: Pipeline, stage: PipelineStage, inputs: Inputs, upstream: dict[str, str]
) -> str:
    technique = stage.technique
    key: dict[str, object] = {
        "technique": technique.name,
        "version": technique.version,
        "settings": technique.model_dump(mode="json"),
        "inputs": {name: inputs.sha256(name) for name in technique.uses},
        "upstream": upstream,
    }
    if stage.texts:
        # The full text, so editing a prompt or rubric re-runs the stages using
        # it; and the placeholder names, which decide how the text is filled.
        key["texts"] = stage.texts
        key["placeholders"] = pipeline.placeholders.model_dump()
    return stable_hash(key)


def _read_cache(
    cache: Cache, stage: PipelineStage, key: str
) -> tuple[BaseModel, list[CallRecord]] | None:
    entry = cache.get(stage.step, key)
    if entry is None:
        return None
    try:
        output = stage.output_type.model_validate(entry["output"])
        calls = [
            CallRecord.model_validate({**c, "cached": True}) for c in entry["calls"]
        ]
    except (KeyError, TypeError, ValidationError):
        return None  # the wrong shape counts as a miss, and is overwritten
    return output, calls
