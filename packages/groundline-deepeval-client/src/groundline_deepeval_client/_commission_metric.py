"""The DeepEval metric for groundline's commission evaluator.

It is built like `GroundlineOmissionMetric`, and the two can run in one
`evaluate()`: each copy DeepEval makes keeps its own result.
"""

from typing import Any

from deepeval.metrics import BaseMetric
from deepeval.test_case import LLMTestCase
from groundline_client import GroundlineSetupError

from ._adapter import (
    FLAGGED_BELOW,
    CommissionEvaluationResult,
    detect_commissions,
    detect_commissions_async,
    require_url_and_key,
)
from ._secret import Secret
from ._translator import (
    SOURCE_FIELDS,
    ChosenSource,
    SourceField,
    choose_source,
    choose_summary,
    commission_outcome_from,
)


class GroundlineCommissionMetric(BaseMetric):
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

    def __init__(
        self,
        *,
        api_url: str | None = None,
        api_key: str | Secret | None = None,
        source_field: SourceField | None = None,
        allow_insecure_http: bool = False,
        verbose_mode: bool = False,
    ) -> None:
        # A tool that prints a traceback's local variables would show the plain
        # key, so it's hidden in a Secret and removed from this frame before
        # anything below can raise. A copy made by evaluate() receives the
        # stored Secret as `api_key`.
        if api_key is not None and not isinstance(api_key, str | Secret):  # pyright: ignore[reportUnnecessaryIsInstance]
            del api_key
            raise GroundlineSetupError("api_key= must be a string.")
        secret = Secret(api_key) if isinstance(api_key, str) else api_key
        del api_key
        if source_field is not None and source_field not in SOURCE_FIELDS:
            raise ValueError(
                "source_field must be one of "
                + ", ".join(f'"{field}"' for field in SOURCE_FIELDS)
                + f", not {source_field!r}."
            )
        require_url_and_key(api_url, secret, allow_insecure_http)

        # evaluate() copies the metric by passing each attribute whose name
        # matches an __init__ argument, so each argument is stored under its own
        # name. The URL and key are stored as given (None when not passed), and
        # each evaluation reads the environment variables again for the missing ones.
        self.api_url = api_url
        self.api_key = secret
        self.source_field: SourceField | None = source_field
        self.allow_insecure_http = allow_insecure_http
        self.verbose_mode = verbose_mode

        self.async_mode = True
        self.strict_mode = False
        self.include_reason = True
        self.evaluation_model = None
        self.score: float | None = None
        self.success: bool | None = None
        self.reason: str | None = None
        self.error: str | None = None
        self.disclaimer: str | None = None
        """groundline's disclaimer for the last evaluation's result."""

    # A property replaces DeepEval's plain `threshold` attribute, so that
    # setting a different threshold raises an error. Setting 0.5 is allowed,
    # because DeepEval does that when it restores a cached result.
    @property
    def threshold(self) -> float:  # pyright: ignore[reportIncompatibleVariableOverride]
        """Fixed at 0.5: a flagged result scores below it."""
        return FLAGGED_BELOW

    @threshold.setter
    def threshold(self, value: Any) -> None:  # pyright: ignore[reportIncompatibleVariableOverride]
        if value == FLAGGED_BELOW:
            return
        raise AttributeError(
            f"The threshold is fixed at {FLAGGED_BELOW}: a summary passes when "
            f"groundline doesn't flag it, and a flagged summary scores below "
            f"{FLAGGED_BELOW}. A different threshold would contradict "
            "groundline's pass or fail."
        )

    # DeepEval's cache finds a saved result by the metric's name and settings,
    # and this metric has the same settings as the omission metric, so its
    # name must differ for the two not to reuse each other's results. Pyright
    # flags this override because DeepEval types `__name__` as the literal
    # "Base Metric". Every metric with its own name differs from it.
    @property
    def __name__(self) -> str:  # pyright: ignore[reportIncompatibleMethodOverride]
        return "Groundline Commission"

    def measure(self, test_case: LLMTestCase, *args: Any, **kwargs: Any) -> float:
        self._clear()
        source = choose_source(test_case, self.source_field)
        result = detect_commissions(
            api_url=self.api_url,
            api_key=self.api_key,
            allow_insecure_http=self.allow_insecure_http,
            source=source.text,
            summary=choose_summary(test_case),
        )
        return self._record(source, result)

    async def a_measure(
        self, test_case: LLMTestCase, *args: Any, **kwargs: Any
    ) -> float:
        self._clear()
        source = choose_source(test_case, self.source_field)
        result = await detect_commissions_async(
            api_url=self.api_url,
            api_key=self.api_key,
            allow_insecure_http=self.allow_insecure_http,
            source=source.text,
            summary=choose_summary(test_case),
        )
        return self._record(source, result)

    def is_successful(self) -> bool:
        return self.error is None and self.success is True

    def _clear(self) -> None:
        """Clear the last evaluation's result before a new one.

        Without this, an evaluation that raises would leave the previous result
        in place, and `is_successful()` would report it as this evaluation's.
        It also clears `error`. A synchronous `evaluate()` measures this object
        itself, not a copy, and with `ignore_errors=True` it leaves its error
        here, which would make a later successful evaluation report a failure.
        """
        self.score = None
        self.success = None
        self.reason = None
        self.error = None
        self.disclaimer = None
        self.verbose_logs = None

    def _record(
        self, source: ChosenSource, result: CommissionEvaluationResult
    ) -> float:
        outcome = commission_outcome_from(result)
        self.score = outcome.score
        self.success = outcome.success
        self.reason = outcome.reason
        self.disclaimer = result.disclaimer
        # DeepEval saves `verbose_logs` with each result in `.deepeval/`,
        # returns it from `evaluate()` and uploads it to Confident AI, but
        # leaves out the `disclaimer` attribute. Setting it on every evaluation
        # keeps the disclaimer with each stored result. DeepEval's own metrics
        # separate their log entries with a line holding a single space.
        self.verbose_logs = (
            f"Disclaimer: {result.disclaimer}\n \nSource read from: {source.field}"
        )
        if self.verbose_mode:
            # DeepEval's runner never prints `verbose_logs`, so this print is
            # the only way the console shows them. It goes to standard output,
            # where DeepEval's own metrics print theirs.
            print(
                f"{self.__name__}\n"
                f"Source read from: {source.field}\n"
                f"Score: {outcome.score} (flagged below {FLAGGED_BELOW})\n"
                f"Reason: {outcome.reason}\n"
                f"Disclaimer: {result.disclaimer}\n"
            )
        return outcome.score
