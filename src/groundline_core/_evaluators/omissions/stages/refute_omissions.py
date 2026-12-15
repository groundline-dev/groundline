"""Refute omissions: a second look at every flagged fact, which can only clear a flag.

Facts the assessment marked partial or absent go, in one call, to a model asked to
find them in the summary. An omission verdict changes to present only when the model
quotes at least three words that really are in the summary and says the whole
fact is there. Nothing is ever made worse, so the summary is still flagged when part of
a critical fact is missing.
"""

from typing import ClassVar, Literal

from pydantic import BaseModel

from groundline_core._core import (
    InputName,
    ParseError,
    PromptTechnique,
    StageContext,
    as_object,
    choice,
    evidence_in,
    reply_list,
    stripped,
    words,
)
from groundline_core._evaluators.omissions.models import (
    AssessCoverageOutput,
    CoverageAssessment,
    OmissionRefutation,
    RankFactsOutput,
    RefuteOmissionsOutput,
)

Found = Literal["full", "partial", "no"]
FOUND: dict[str, Found] = {"full": "full", "partial": "partial", "no": "no"}
MIN_QUOTE_WORDS = 3


class OmissionRefutationAnswer(BaseModel):
    found: Found
    quote: str | None


class RefuteOmissionsStandard(PromptTechnique):
    name: ClassVar[str] = "refute_omissions.standard"
    step: ClassVar[str] = "refute_omissions"
    reads: ClassVar[tuple[str, ...]] = ("rank_facts", "assess_coverage")
    uses: ClassVar[tuple[InputName, ...]] = ("summary",)
    can_disable: ClassVar[bool] = True

    prompt: str = "refute_omissions_v1"
    """The profile prompt to use."""

    def profile_texts(self) -> tuple[str, ...]:
        return (self.prompt,)

    async def run(self, ctx: StageContext) -> RefuteOmissionsOutput:
        assessments = ctx.output("assess_coverage", AssessCoverageOutput).assessments
        facts = {f.id: f for f in ctx.output("rank_facts", RankFactsOutput).facts}
        flagged = [a for a in assessments if a.omission_verdict != "present"]
        if not flagged:
            return RefuteOmissionsOutput(assessments=assessments, log=[])

        block = "\n".join(f"{a.fact_id}: {facts[a.fact_id].text}" for a in flagged)
        prompt = ctx.fill(ctx.text(self.prompt), flagged_facts=block)
        ids = [a.fact_id for a in flagged]
        answers = await self.ask(
            ctx, prompt, lambda reply: parse_omission_refutation(reply, ids)
        )
        return apply_omission_refutation(assessments, answers, ctx.summary)

    def passthrough(self, ctx: StageContext) -> RefuteOmissionsOutput:
        return RefuteOmissionsOutput(
            assessments=ctx.output("assess_coverage", AssessCoverageOutput).assessments,
            log=[],
        )


def parse_omission_refutation(
    reply: str, ids: list[str]
) -> dict[str, OmissionRefutationAnswer]:
    answers: dict[str, OmissionRefutationAnswer] = {}
    for raw in reply_list(reply, "facts"):
        item = as_object(raw)
        if item is None:
            raise ParseError('every entry in "facts" must be an object')
        if item.get("id") not in ids:
            raise ParseError("an entry has an unknown or missing fact id")
        fid: str = item["id"]
        found = choice(item, "found", FOUND)
        if found is None:
            raise ParseError(f"{fid}: found must be one of {', '.join(FOUND)}")
        answers[fid] = OmissionRefutationAnswer(
            found=found, quote=stripped(item.get("quote"))
        )
    missing = [i for i in ids if i not in answers]
    if missing:
        raise ParseError(f"missing fact ids: {', '.join(missing)}")
    return answers


def apply_omission_refutation(
    assessments: list[CoverageAssessment],
    answers: dict[str, OmissionRefutationAnswer],
    summary: str,
) -> RefuteOmissionsOutput:
    """Clear a flag only when refute found the whole fact and its quote checks out."""
    final: list[CoverageAssessment] = []
    log: list[OmissionRefutation] = []
    for a in assessments:
        answer = answers.get(a.fact_id)
        if answer is None:
            final.append(a)
            continue
        quote = answer.quote
        verified = (
            quote is not None
            and len(words(quote)) >= MIN_QUOTE_WORDS
            and evidence_in(quote, summary)
        )
        new = a
        if verified and answer.found == "full":
            new = a.model_copy(
                update={
                    "omission_verdict": "present",
                    "quote": quote,
                    "quote_found": True,
                }
            )
        final.append(new)
        log.append(
            OmissionRefutation(
                id=a.fact_id,
                found=answer.found,
                quote=quote,
                quote_found=verified,
                from_omission_verdict=a.omission_verdict,
                to_omission_verdict=new.omission_verdict,
                flipped=new.omission_verdict != a.omission_verdict,
            )
        )
    return RefuteOmissionsOutput(assessments=final, log=log)
