"""Omission detection's data: facts, coverage assessments, and each step's output."""

from typing import Literal

from groundline_core._evaluators.models import Frozen, Severity

OmissionVerdict = Literal["present", "partial", "absent"]
OMISSION_VERDICTS: dict[str, OmissionVerdict] = {
    "present": "present",
    "partial": "partial",
    "absent": "absent",
}


class Fact(Frozen):
    """Something the source establishes that a complete summary should record."""

    id: str
    text: str
    evidence: str
    """A quote from the source supporting the fact."""
    evidence_found: bool | None = None
    """Whether that quote really is in the source."""


class RankedFact(Fact):
    severity: Severity | None
    """None when ranking is switched off."""
    rank: int
    rationale: str = ""


class CoverageAssessment(Frozen):
    """How the summary covers one fact: how fully it records it, with the quote
    that shows it and how sure the evaluator is."""

    fact_id: str
    omission_verdict: OmissionVerdict
    quote: str | None = None
    """The passage of the summary that records the fact (none if absent)."""
    quote_found: bool | None = None
    """Whether that quote really is in the summary."""
    omission_confidence: float | None = None
    """Confidence from 0 to 1 that the summary does not fully record the fact."""


class OmissionRefutation(Frozen):
    """What refute decided about one flagged fact."""

    id: str
    found: Literal["full", "partial", "no"]
    quote: str | None
    quote_found: bool
    from_omission_verdict: OmissionVerdict
    to_omission_verdict: OmissionVerdict
    flipped: bool


class Omission(Frozen):
    """A fact the summary leaves out or only partly records."""

    id: str
    text: str
    severity: Severity | None
    rank: int
    omission_verdict: OmissionVerdict
    quote: str | None
    omission_confidence: float | None


# --- step outputs -----------------------------------------------------------


class ExtractFactsOutput(Frozen):
    facts: list[Fact]


class RankFactsOutput(Frozen):
    facts: list[RankedFact]
    """In rank order: by severity, then the order the model listed them."""


class AssessCoverageOutput(Frozen):
    assessments: list[CoverageAssessment]
    """In rank order."""


class RefuteOmissionsOutput(Frozen):
    assessments: list[CoverageAssessment]
    """The assessments after refute; refute can only clear a flag."""
    log: list[OmissionRefutation]


class AggregateCoverageOutput(Frozen):
    total: int
    present: int
    partial: int
    absent: int
    absent_ratio: float
    """Absent facts over all facts."""
    weighted_absent_ratio: float | None
    """Absent weight over total weight, by severity (None when off)."""
    omissions: list[Omission]
    """Facts not fully recorded, in rank order."""
    quote_not_found: list[str]
    """Facts whose assessment quote isn't in the summary."""
    evidence_not_found: list[str]
    """Facts whose evidence quote isn't in the source."""
