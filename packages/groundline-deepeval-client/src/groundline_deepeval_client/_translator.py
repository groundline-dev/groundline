"""Reads the source and summary from a DeepEval test case, and turns
groundline's result into DeepEval's pass or fail, score and reason."""

from dataclasses import dataclass
from typing import Literal, cast, get_args

from deepeval.errors import MissingTestCaseParamsError
from deepeval.test_case import LLMTestCase

from ._adapter import CommissionEvaluationResult, OmissionResult

SourceField = Literal["retrieval_context", "context", "input"]
# Without `source_field`, the metric reads the first of these fields that has
# text. Test cases for FaithfulnessMetric use retrieval_context, for
# HallucinationMetric context, and for SummarizationMetric input, so all three
# work unchanged. `input` is last because test cases for FaithfulnessMetric and
# HallucinationMetric keep a prompt there.
SOURCE_FIELDS: tuple[SourceField, ...] = get_args(SourceField)


class MissingTextError(MissingTestCaseParamsError, ValueError):
    """Raised when a test case has no summary or no source to check.

    With `ErrorConfig(skip_on_missing_params=True)`, DeepEval skips a test case
    only when a metric raises `MissingTestCaseParamsError`, as its own metrics
    do. Any other error stops the run. The class also inherits `ValueError`, so
    code that catches `ValueError` still catches it.
    """


@dataclass(frozen=True)
class ChosenSource:
    field: str
    """The test case field the source came from."""
    text: str


@dataclass(frozen=True)
class Outcome:
    success: bool
    score: float
    reason: str


def _item_text(item: object) -> str:
    """Return the text of a string item, or the `context` of a labelled one.

    The labelled `RetrievedContextData` exists only from DeepEval 4.0, so the code
    reads its `context` attribute instead of importing it.
    """
    if isinstance(item, str):
        return item
    text = getattr(item, "context", None)
    return text if isinstance(text, str) else ""


def _field_text(test_case: LLMTestCase, field: str) -> str:
    """Return the field's non-blank items, joined with a blank line."""
    value: object = getattr(test_case, field, None)
    items: list[object]
    if isinstance(value, str):
        items = [value]
    elif isinstance(value, list):
        items = list(cast(list[object], value))
    else:
        items = []
    texts = [text for text in map(_item_text, items) if text.strip()]
    return "\n\n".join(texts)


def choose_source(test_case: LLMTestCase, field: str | None = None) -> ChosenSource:
    """Return the source to check the summary against, and its field.

    With `field`, reads only that field. Without it, reads the first of
    `SOURCE_FIELDS` that has text. Raises `MissingTextError` when there's no
    source.
    """
    if field is not None:
        text = _field_text(test_case, field)
        if not text:
            raise MissingTextError(
                f"The test case's {field} is empty, and the metric was created "
                f'with source_field="{field}", so it reads the source only from '
                f"{field}."
            )
        return ChosenSource(field=field, text=text)
    for default_field in SOURCE_FIELDS:
        text = _field_text(test_case, default_field)
        if text:
            return ChosenSource(field=default_field, text=text)
    raise MissingTextError(
        "The test case has no source text to check the summary against: "
        "retrieval_context, context and input are all empty. Put the source "
        "in one of them."
    )


def choose_summary(test_case: LLMTestCase) -> str:
    """Return the test case's `actual_output`.

    Raises `MissingTextError` when it's empty.
    """
    summary = test_case.actual_output
    if summary is None or not summary.strip():
        raise MissingTextError(
            "The test case has no summary to check: actual_output is empty."
        )
    return summary


def outcome_from(result: OmissionResult) -> Outcome:
    """Return DeepEval's pass or fail, score and reason. A flagged result fails."""
    if result.omitted_facts:
        reason = "Omitted: " + " ".join(result.omitted_facts)
    else:
        reason = "No omissions."
    return Outcome(success=not result.flagged, score=result.score, reason=reason)


_DISPLAY_SAFE = str.maketrans({"[": "(", "]": ")", "|": "/"})


def display_safe(text: str) -> str:
    """Return `text` on one line, with the characters DeepEval's displays
    misread replaced.

    DeepEval's results table reads square brackets as formatting: it drops
    "[per chart]", and a closing tag such as "[/day]" raises an error that
    stops the run after every evaluation has been paid for. Its Markdown
    export puts the reason in a table cell, which a `|` would end. So square
    brackets become round ones and `|` becomes `/`. A claim or fact quotes the
    summary or source, which can span lines, so its whitespace is collapsed.
    """
    return " ".join(text.split()).translate(_DISPLAY_SAFE)


NEEDS_A_LOOK = "A flag means the summary needs a look, not that a statement is wrong."


def commission_outcome_from(result: CommissionEvaluationResult) -> Outcome:
    """Return DeepEval's pass or fail, score and reason. A flagged result fails.

    The reason names the preset that ran, then lists each claim the evaluator
    couldn't find in the source on its own line, numbered in the API's order
    (most important first), with its severity and commission verdict. A
    flagged result ends with a line saying a flag means the summary needs a
    look. A result can pass and still list claims, when none of them is
    critical.
    """
    evaluator = f"The {display_safe(result.pipeline)} evaluator"
    if not result.commissions:
        reason = f"{evaluator} listed no claims to check."
    else:
        count = len(result.commissions)
        lines = [
            f"{evaluator} couldn't find {count} claim{'' if count == 1 else 's'} "
            "in the source, most important first:",
            *(
                f"{number}. ({commission.severity or 'ungraded'}, "
                f'{commission.commission_verdict}) "{display_safe(commission.claim)}"'
                for number, commission in enumerate(result.commissions, 1)
            ),
        ]
        if result.flagged:
            lines.append(NEEDS_A_LOOK)
        reason = "\n".join(lines)
    return Outcome(success=not result.flagged, score=result.score, reason=reason)
