"""Rank facts: grade each fact's severity with the profile's rubric, and order them.

Rank order is severity (critical, supporting, peripheral), then the order the
model listed them in (it's asked to list the most important first). Every fact
appears exactly once; nothing is dropped.
"""

from typing import ClassVar

from groundline_core._core import (
    InputName,
    ParseError,
    PromptTechnique,
    StageContext,
    as_object,
    choice,
    reply_list,
)
from groundline_core._evaluators.models import SEVERITIES, Severity
from groundline_core._evaluators.omissions.models import (
    ExtractFactsOutput,
    Fact,
    RankedFact,
    RankFactsOutput,
)


class RankFactsStandard(PromptTechnique):
    name: ClassVar[str] = "rank_facts.standard"
    step: ClassVar[str] = "rank_facts"
    reads: ClassVar[tuple[str, ...]] = ("extract_facts",)
    uses: ClassVar[tuple[InputName, ...]] = ("source",)
    can_disable: ClassVar[bool] = True

    prompt: str = "rank_facts_v1"
    """The profile prompt to use."""
    rubric: str = "severity_v1"
    """The profile's severity rubric to grade with."""

    def profile_texts(self) -> tuple[str, ...]:
        return (self.prompt, self.rubric)

    async def run(self, ctx: StageContext) -> RankFactsOutput:
        facts = ctx.output("extract_facts", ExtractFactsOutput).facts
        if not facts:
            return RankFactsOutput(facts=[])
        prompt = ctx.fill(
            ctx.text(self.prompt),
            facts=facts_block(facts),
            rubric=ctx.text(self.rubric),
        )
        return await self.ask(ctx, prompt, lambda reply: parse_ranking(reply, facts))

    def passthrough(self, ctx: StageContext) -> RankFactsOutput:
        """Ranking off: extraction order, no severity (every fact weighs 1)."""
        facts = ctx.output("extract_facts", ExtractFactsOutput).facts
        return RankFactsOutput(
            facts=[ranked(f, severity=None, rank=i) for i, f in enumerate(facts, 1)]
        )


def ranked(
    fact: Fact, *, severity: Severity | None, rank: int, rationale: str = ""
) -> RankedFact:
    return RankedFact(
        **fact.model_dump(), severity=severity, rank=rank, rationale=rationale
    )


def facts_block(facts: list[Fact]) -> str:
    return "\n".join(f'{f.id}: {f.text}  (evidence: "{f.evidence}")' for f in facts)


def parse_ranking(reply: str, facts: list[Fact]) -> RankFactsOutput:
    by_id = {f.id: f for f in facts}
    graded: list[tuple[Fact, Severity, str]] = []
    seen: set[str] = set()
    for raw in reply_list(reply, "facts"):
        item = as_object(raw)
        if item is None:
            raise ParseError('every entry in "facts" must be an object')
        fid = item.get("id")
        if not isinstance(fid, str) or fid not in by_id:
            raise ParseError("an entry has an unknown or missing fact id")
        if fid in seen:
            raise ParseError(f"fact id {fid} appears more than once")
        seen.add(fid)
        severity = choice(item, "severity", SEVERITIES)
        if severity is None:
            raise ParseError(f"{fid}: severity is not one of {', '.join(SEVERITIES)}")
        graded.append((by_id[fid], severity, str(item.get("why", "")).strip()))
    missing = [f.id for f in facts if f.id not in seen]
    if missing:
        raise ParseError(f"missing fact ids: {', '.join(missing)}")

    # A stable sort keeps the model's order within each severity.
    order = list(SEVERITIES)
    graded.sort(key=lambda g: order.index(g[1]))
    return RankFactsOutput(
        facts=[
            ranked(fact, severity=severity, rank=i, rationale=why)
            for i, (fact, severity, why) in enumerate(graded, 1)
        ]
    )
