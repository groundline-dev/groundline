"""`POST /v1/commissions`: run a built-in commission evaluator on one summary: the
quick one unless the caller chooses the lean one.

The request and response are models of their own, not the evaluator
configuration's, so the API's contract doesn't change when the internals do.
Every finished evaluation answers 200, flagged or not (ADR 0008). No response
or log line ever holds text from the source or summary; see
`groundline_core.api.common`.
"""

import logging
import time
from typing import Annotated, Literal, get_args

from fastapi import APIRouter, Depends
from pydantic import ConfigDict, Field

from groundline_core._core import ModelClient
from groundline_core._evaluate import (
    DEFAULT_COMMISSIONS_EVALUATOR,
    CommissionEvaluator,
    evaluate,
)
from groundline_core._evaluators.report import cost_line, result_line
from groundline_core._findings import EXPLANATIONS
from groundline_core._result import Finding, Flagging
from groundline_core._settings import ENV_FILE
from groundline_core.api.common import (
    EvaluationRequest,
    EvaluationResponse,
    Metadata,
    begin_evaluation,
    build_evaluation_response,
    evaluation_failures,
    evaluation_responses,
    example_disclaimer,
    model_client,
)
from groundline_core.auth import require_api_key
from groundline_core.builtin_configs import load_builtin_config

logger = logging.getLogger("groundline.api")

router = APIRouter()


def _evaluator_choices() -> str:
    """What each choosable evaluator runs and how it was measured, from the built-in
    configurations' own descriptions, so the docs can't drift from them."""
    lines = ["Which built-in evaluator to run."]
    for name in get_args(CommissionEvaluator):
        default = " (the default)" if name == DEFAULT_COMMISSIONS_EVALUATOR else ""
        lines.append(f"`{name}`{default}: {load_builtin_config(name).description}")
    return "\n\n".join(lines)


class CommissionsRequest(EvaluationRequest):
    evaluator: CommissionEvaluator = Field(
        default=DEFAULT_COMMISSIONS_EVALUATOR, description=_evaluator_choices()
    )


class CommissionsFlagging(Flagging):
    highest_critical_confidence: float
    """The highest unsupported confidence among the critical commissions; 0 if
    there are none."""


class CommissionsMetadata(Metadata[CommissionsFlagging]):
    pass


class CommissionsResponse(
    EvaluationResponse[Literal["commissions"], CommissionsMetadata]
):
    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "detects": "commissions",
                    "flagged": True,
                    "score": 0.1,
                    "findings": [
                        {
                            "type": "commission",
                            "severity": "critical",
                            "verdict": "contradicted",
                            "confidence": 0.97,
                            "statement": "Motrin 800 mg every 6 hours for a week.",
                            "source_evidence": (
                                "Take Motrin 600 mg every 6 hours for a week"
                            ),
                            "summary_evidence": None,
                            "evidence_found": True,
                            "explanation": EXPLANATIONS["commission", "contradicted"],
                        }
                    ],
                    "counts": None,
                    "metadata": {
                        "evaluator": "commission_quick",
                        "flagging": {
                            "highest_critical_confidence": 0.97,
                            "threshold_for_flagging": 0.85,
                        },
                        "usage": {
                            "calls": 1,
                            "input_tokens": 714,
                            "output_tokens": 174,
                            "cost_usd": 0.0001584,
                        },
                        "disclaimer": example_disclaimer(DEFAULT_COMMISSIONS_EVALUATOR),
                    },
                }
            ]
        }
    )

    score: float
    """From 0 to 1. Higher is better. A score below 0.5 means the summary is
    flagged, and a summary passes at 0.5 or above; the flag is exactly
    the decide_flag step's. The score is the highest critical confidence turned
    around and rescaled around the threshold for flagging. A flag means a claim
    wasn't found in the source, for a reviewer to check; the score doesn't say how
    good the summary is overall. A summary with no claims the source fails to support
    scores 1."""
    findings: list[Finding]
    """The claims in the summary that the source doesn't support, most important
    first."""


@router.post(
    "/commissions",
    operation_id="evaluate_commissions",
    dependencies=[Depends(begin_evaluation), Depends(require_api_key)],
    responses=evaluation_responses(load_builtin_config(DEFAULT_COMMISSIONS_EVALUATOR)),
)
async def commissions(
    request: CommissionsRequest,
    client: Annotated[ModelClient | None, Depends(model_client)],
) -> CommissionsResponse:
    """Find the claims a summary makes that its source doesn't support, and
    whether to flag it.

    Runs a built-in commission evaluator (often called hallucination detection),
    chosen with `evaluator`: `commission_quick` by default, or
    `commission_reverse_lean`. The `evaluator` field says what each runs, how it was
    measured, what it costs and whether it is confirmed to its pre-registered
    standard.
    Each evaluator flags at its own threshold, and both answer in the same shape. A
    claim is a commission if the source contradicts it or never mentions it.
    Answers 200 for every finished evaluation, flagged or not."""
    config = load_builtin_config(request.evaluator)
    started = time.perf_counter()
    with evaluation_failures():
        result = await evaluate(
            request.source,
            request.summary,
            config=config,
            client=client,
            env_file=ENV_FILE,
        )
    response = build_evaluation_response(result, CommissionsResponse)
    logger.info(
        "evaluated a summary: %s · %d commissions · %s",
        result_line(result),
        len(response.findings),
        cost_line(result, time.perf_counter() - started),
    )
    return response
