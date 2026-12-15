"""Assess coverage: one model call decides, for every fact, how fully the summary
records it.

For each fact the model answers present, partial or absent, quotes the summary
passage that records it (verified here), and gives a 0-100 confidence that the
summary does not fully record it. score = confidence / 100, which is what the
threshold for flagging applies to.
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
    VERDICT_LABELS,
    AssessCoverageOutput,
    RankedFact,
    RankFactsOutput,
    Verdict,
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
            return AssessCoverageOutput(verdicts=[])
        block = "\n".join(f"{f.id}: {f.fact}" for f in facts)
        prompt = ctx.fill(ctx.text(self.prompt), facts=block)
        return await self.ask(
            ctx, prompt, lambda reply: parse_batch_verdicts(reply, facts, ctx.summary)
        )


def parse_batch_verdicts(
    reply: str, facts: list[RankedFact], summary: str
) -> AssessCoverageOutput:
    """One verdict per fact, in rank order; every fact exactly once."""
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
        verdicts=[_verdict(f.id, by_id[f.id], summary) for f in facts]
    )


def _verdict(fact_id: str, item: dict[str, Any], summary: str) -> Verdict:
    label = choice(item, "verdict", VERDICT_LABELS)
    if label is None:
        raise ParseError(
            f"{fact_id}: verdict is not one of {', '.join(VERDICT_LABELS)}"
        )
    quote = stripped(item.get("quote"))
    if label != "absent" and quote is None:
        raise ParseError(f'{fact_id}: a "{label}" verdict needs a quote from the note')
    score = percent(item, "missing_confidence", fact_id)
    return Verdict(
        fact_id=fact_id,
        label=label,
        quote=quote,
        quote_found=evidence_in(quote, summary) if quote else None,
        score=score,
    )
