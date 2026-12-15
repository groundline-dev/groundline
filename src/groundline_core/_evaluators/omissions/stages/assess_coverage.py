"""Assess coverage: one model call decides, for every fact, how fully the summary
records it.

For each fact the model answers present, partial or absent, quotes the summary
passage that records it (verified here), and gives a 0-100 confidence that the
summary does not fully record it. omission_confidence = confidence / 100, which
is what the threshold for flagging applies to.
"""

from typing import Any, ClassVar

from groundline_core._core import (
    Effort,
    InputName,
    ParseError,
    PromptTechnique,
    StageContext,
    as_object,
    choice,
    evidence_in,
    percent,
    reply_list,
    stripped,
)
from groundline_core._evaluators.omissions.models import (
    OMISSION_VERDICTS,
    AssessCoverageOutput,
    CoverageAssessment,
    RankedFact,
    RankFactsOutput,
)


class AssessCoverageStandard(PromptTechnique):
    name: ClassVar[str] = "assess_coverage.standard"
    step: ClassVar[str] = "assess_coverage"
    reads: ClassVar[tuple[str, ...]] = ("rank_facts",)
    uses: ClassVar[tuple[InputName, ...]] = ("summary",)

    prompt: str = "assess_coverage_v1"
    """The profile prompt to use."""
    effort: Effort = "medium"
    """How much effort the model spends: low, medium, high, xhigh or max."""

    def profile_texts(self) -> tuple[str, ...]:
        return (self.prompt,)

    async def run(self, ctx: StageContext) -> AssessCoverageOutput:
        facts = ctx.output("rank_facts", RankFactsOutput).facts
        if not facts:
            return AssessCoverageOutput(assessments=[])
        block = "\n".join(f"{f.id}: {f.text}" for f in facts)
        prompt = ctx.fill(ctx.text(self.prompt), facts=block)
        return await self.ask(
            ctx,
            prompt,
            lambda reply: parse_batch_assessments(reply, facts, ctx.summary),
        )


def parse_batch_assessments(
    reply: str, facts: list[RankedFact], summary: str
) -> AssessCoverageOutput:
    """One assessment per fact, in rank order; every fact exactly once."""
    by_id: dict[str, dict[str, Any]] = {}
    for raw in reply_list(reply, "facts"):
        item = as_object(raw)
        if item is not None and isinstance(item.get("id"), str):
            if item["id"] in by_id:
                known = any(f.id == item["id"] for f in facts)
                name = item["id"] if known else "an unknown fact id"
                raise ParseError(f"{name} appears twice")
            by_id[item["id"]] = item
    missing = [f.id for f in facts if f.id not in by_id]
    if missing:
        raise ParseError(f"no verdict for {', '.join(missing)}")
    return AssessCoverageOutput(
        assessments=[_assessment(f.id, by_id[f.id], summary) for f in facts]
    )


def _assessment(fact_id: str, item: dict[str, Any], summary: str) -> CoverageAssessment:
    # The reply's keys (`verdict`, `missing_confidence`) are the prompt's words.
    omission_verdict = choice(item, "verdict", OMISSION_VERDICTS)
    if omission_verdict is None:
        raise ParseError(
            f"{fact_id}: verdict is not one of {', '.join(OMISSION_VERDICTS)}"
        )
    quote = stripped(item.get("quote"))
    if omission_verdict != "absent" and quote is None:
        raise ParseError(
            f'{fact_id}: a "{omission_verdict}" verdict needs a quote from the note'
        )
    omission_confidence = percent(item, "missing_confidence", fact_id)
    return CoverageAssessment(
        fact_id=fact_id,
        omission_verdict=omission_verdict,
        quote=quote,
        quote_found=evidence_in(quote, summary) if quote else None,
        omission_confidence=omission_confidence,
    )
