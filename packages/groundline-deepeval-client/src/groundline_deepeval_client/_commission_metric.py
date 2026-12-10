"""The DeepEval metric for groundline's commission evaluator."""

from ._adapter import (
    CommissionEvaluationResult,
    detect_commissions,
    detect_commissions_async,
)
from ._base_metric import GroundlineMetric
from ._translator import Outcome, commission_outcome_from


class GroundlineCommissionMetric(GroundlineMetric[CommissionEvaluationResult]):
    """Checks each test case's summary (`actual_output`) for claims the
    commission evaluator couldn't find in the source.

    The source is the first of `retrieval_context`, `context` and `input` that
    has text, or the field named by `source_field`. The URL and API key come
    from `api_url` and `api_key`, or from the `GROUNDLINE_API_URL` and
    `GROUNDLINE_API_KEY` environment variables. An `http://` URL works only for
    a server on this machine, with `allow_insecure_http=True`. A test case
    passes when groundline doesn't flag its summary. The package README has
    the details.
    """

    metric_name = "Groundline Commission"

    def _detect(self, source: str, summary: str) -> CommissionEvaluationResult:
        return detect_commissions(
            api_url=self.api_url,
            api_key=self.api_key,
            allow_insecure_http=self.allow_insecure_http,
            source=source,
            summary=summary,
        )

    async def _detect_async(
        self, source: str, summary: str
    ) -> CommissionEvaluationResult:
        return await detect_commissions_async(
            api_url=self.api_url,
            api_key=self.api_key,
            allow_insecure_http=self.allow_insecure_http,
            source=source,
            summary=summary,
        )

    def _outcome(self, result: CommissionEvaluationResult) -> Outcome:
        return commission_outcome_from(result)
