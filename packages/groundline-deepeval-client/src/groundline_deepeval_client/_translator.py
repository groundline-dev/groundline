"""Reads the source and summary from a DeepEval test case, and turns
groundline's result into DeepEval's pass or fail, score and reason."""

from dataclasses import dataclass
from typing import Literal, cast, get_args

from deepeval.errors import MissingTestCaseParamsError
from deepeval.test_case import LLMTestCase

from ._adapter import Omission, OmissionEvaluationResult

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

    The labelled `RetrievedContextData` exists only in later DeepEval 4 releases
    (4.0.0 doesn't have it), so the code reads its `context` attribute instead of
    importing it.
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


_PLAIN_LOOK_ALIKES = str.maketrans("[]|", "()/")


def _reason_text(text: str) -> str:
    """Return text from the API as it goes in the reason: on one line, with
    round brackets in place of square ones and "/" in place of "|".

    DeepEval 4.3.7 draws its terminal report with `rich`, which reads square
    brackets as style tags. It drops "[per chart]" from the table, and a
    closing tag such as "[/day]" raises an error that stops the whole run after
    every evaluation has been paid for. DeepEval's Markdown export puts the
    reason in a table cell without escaping "|", so a pipe ends the cell and a
    Markdown viewer drops the rest of the reason. Escaping either character
    instead would show backslashes where the reason isn't read as formatting,
    such as `.deepeval/` and Confident AI.
    Whitespace, line breaks included, becomes single spaces, so the text can't
    start a line that looks like another omission.
    """
    return " ".join(text.translate(_PLAIN_LOOK_ALIKES).split())


def _omission_line(number: int, omission: Omission) -> str:
    """Return one numbered line of the reason, such as
    `1. (critical, absent) The patient is allergic to penicillin.`

    The labels go in round brackets for the reason `_reason_text` gives.
    """
    labels = [omission.severity, omission.omission_verdict]
    label = ", ".join(text for text in labels if text is not None)
    return f"{number}. ({label}) {_reason_text(omission.omitted_fact)}"


def outcome_from(result: OmissionEvaluationResult) -> Outcome:
    """Return DeepEval's pass or fail, score and reason. A flagged result fails.

    The reason's first line names the evaluator and counts the omissions, and
    each omission follows on its own line, in the order the API sent them. With
    two or more omissions, the first line also says whether they're ranked by
    importance.
    """
    omissions = result.omissions
    heading = f"The {_reason_text(result.evaluator)} evaluator found"
    if not omissions:
        reason = f"{heading} no omissions."
    else:
        if len(omissions) == 1:
            heading += " 1 omission:"
        elif all(omission.severity is not None for omission in omissions):
            heading += f" {len(omissions)} omissions, most important first:"
        else:
            heading += f" {len(omissions)} omissions, not ranked by importance:"
        lines = [
            _omission_line(number, omission)
            for number, omission in enumerate(omissions, start=1)
        ]
        reason = "\n".join([heading, *lines])
    return Outcome(success=not result.flagged, score=result.score, reason=reason)
