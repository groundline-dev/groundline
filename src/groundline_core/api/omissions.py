"""`POST /v1/omissions`: run the built-in omission evaluator on one summary.

The request and response are models of their own, not the evaluator
configuration's, so the API's contract doesn't change when the internals do.
Every finished evaluation answers 200, flagged or not (ADR 0008). No response
or log line ever holds text from the source or summary: error messages are
either written to be safe, or left to `groundline_core.api.errors`, which never
repeats one.
"""

import logging
import time
from typing import Annotated, Literal

from fastapi import APIRouter, Depends
from pydantic import ConfigDict

from groundline_core._core import ModelClient
from groundline_core._evaluate import DEFAULT_OMISSIONS_EVALUATOR, evaluate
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


class OmissionsRequest(EvaluationRequest):
    pass


class OmissionsFlagging(Flagging):
    highest_critical_confidence: float
    """The highest omission confidence among critical facts still flagged, with
    partials at half weight; 0 if there are none."""


class OmissionsMetadata(Metadata[OmissionsFlagging]):
    pass


class OmissionsResponse(EvaluationResponse[Literal["omissions"], OmissionsMetadata]):
    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "detects": "omissions",
                    "flagged": False,
                    "score": 0.7444,
                    "findings": [
                        {
                            "type": "omission",
                            "severity": "critical",
                            "verdict": "partial",
                            "confidence": 0.85,
                            "statement": "Allergy to penicillin, which causes a rash.",
                            "source_evidence": "Penicillin, it gives me a rash.",
                            "summary_evidence": "Allergic to penicillin.",
                            "evidence_found": True,
                            "explanation": EXPLANATIONS["omission", "partial"],
                        },
                        {
                            "type": "omission",
                            "severity": "critical",
                            "verdict": "partial",
                            "confidence": 0.92,
                            "statement": (
                                "Motrin (ibuprofen) 600 mg every 6 hours for one week."
                            ),
                            "source_evidence": (
                                "Take Motrin 600 mg every 6 hours for a week"
                            ),
                            "summary_evidence": (
                                "Motrin 800 mg every 6 hours for a week."
                            ),
                            "evidence_found": True,
                            "explanation": EXPLANATIONS["omission", "partial"],
                        },
                    ],
                    "counts": {"total": 4, "present": 2, "partial": 2, "absent": 0},
                    "metadata": {
                        "evaluator": "omission_all_opus",
                        "flagging": {
                            "highest_critical_confidence": 0.46,
                            "threshold_for_flagging": 0.9,
                        },
                        "usage": {
                            "calls": 4,
                            "input_tokens": 3519,
                            "output_tokens": 1134,
                            "cost_usd": 0.036756,
                        },
                        "disclaimer": example_disclaimer(DEFAULT_OMISSIONS_EVALUATOR),
                    },
                }
            ]
        }
    )

    score: float
    """From 0 to 1. Higher is better. A score below 0.5 means the summary is
    flagged, and a summary passes at 0.5 or above; the flag is exactly
    the decide_flag step's. The score is the highest critical confidence turned
    around and rescaled around the threshold for flagging. It shows whether a
    critical omission was found, not how good the summary is overall. A source with
    no facts scores 1: nothing critical was found, and `counts.total` is 0."""
    findings: list[Finding]
    """The facts not fully recorded, most important first."""


@router.post(
    "/omissions",
    operation_id="evaluate_omissions",
    dependencies=[Depends(begin_evaluation), Depends(require_api_key)],
    responses=evaluation_responses(load_builtin_config(DEFAULT_OMISSIONS_EVALUATOR)),
)
async def omissions(
    request: OmissionsRequest,
    client: Annotated[ModelClient | None, Depends(model_client)],
) -> OmissionsResponse:
    """Find the facts a summary leaves out, and whether to flag it.

    Runs the built-in all-Opus omission evaluator, which costs about $0.21 for a
    typical clinical note. Set the client timeout above the configured
    whole-evaluation limit, which defaults to 120 seconds, to allow time for request
    and response transfer. Answers 200 for every finished evaluation, flagged or
    not."""
    config = load_builtin_config(DEFAULT_OMISSIONS_EVALUATOR)
    started = time.perf_counter()
    with evaluation_failures():
        result = await evaluate(
            request.source,
            request.summary,
            config=config,
            client=client,
            env_file=ENV_FILE,
        )
    response = build_evaluation_response(result, OmissionsResponse)
    logger.info(
        "evaluated a summary: %s · %d omissions · %s",
        result_line(result),
        len(response.findings),
        cost_line(result, time.perf_counter() - started),
    )
    return response
