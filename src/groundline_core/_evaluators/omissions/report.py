"""Presenting omission detection: a terminal report."""

from groundline_core._evaluators.omissions.models import AggregateCoverageOutput
from groundline_core._evaluators.report import (
    cost_line,
    evaluator_line,
    number,
    result_line,
    row,
    score_text,
)
from groundline_core._result import EvaluationResult

LABEL_WIDTH = 20


def render_report(
    result: EvaluationResult, *, source: str, summary: str, seconds: float
) -> str:
    # What could not be verified isn't in the result's fields.
    coverage = result.run.output("aggregate_coverage", AggregateCoverageOutput)

    lines = [
        _row("Omission detection", f"{source} · {summary}"),
        _row("Evaluator", evaluator_line(result)),
        _row("Result", result_line(result)),
        _row("Omission score", score_text(result)),
    ]
    lines += [_row("Warning", warning) for warning in result.warnings]

    lines += ["", "Not fully recorded (rank order):"]
    if result.findings:
        lines.append(
            f"  {'severity':<10}  {'verdict':<7}  {'omission_confidence':<19}  fact"
        )
        for finding in result.findings:
            confidence = number(finding.confidence)
            severity = finding.severity or "-"
            lines.append(
                f"  {severity:<10}  {finding.verdict:<7}  {confidence:<19}  "
                f"{finding.statement}"
            )
    else:
        lines.append("  none")

    not_verified: list[str] = []
    if coverage.quote_not_found:
        not_verified.append(
            "quote not found in summary: " + ", ".join(coverage.quote_not_found)
        )
    if coverage.evidence_not_found:
        not_verified.append(
            "evidence not found in source: " + ", ".join(coverage.evidence_not_found)
        )

    if result.counts is not None:
        counts = result.counts
        lines += [
            "",
            f"{counts.total} facts: {counts.present} present · "
            f"{counts.partial} partial · {counts.absent} absent",
        ]
    if not_verified:
        lines.append(_row("Not verified", " · ".join(not_verified)))
    lines.append(_row("Cost", cost_line(result, seconds)))
    return "\n".join(lines)


def _row(label: str, value: str) -> str:
    return row(label, value, width=LABEL_WIDTH)
