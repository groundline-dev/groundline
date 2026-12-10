"""What the omission and commission metrics share.

Each metric adds only its name, the adapter call for its evaluator, and the
function that turns that evaluator's result into a reason. Everything else
lives here, so a change to setup, pass or fail, or the stored result applies
to both metrics at once.
"""

from typing import Any, ClassVar, Protocol

from deepeval.metrics import BaseMetric
from deepeval.test_case import LLMTestCase
from groundline_client import GroundlineSetupError

from ._adapter import FLAGGED_BELOW, require_url_and_key, server_label
from ._secret import Secret
from ._translator import (
    SOURCE_FIELDS,
    ChosenSource,
    Outcome,
    SourceField,
    choose_source,
    choose_summary,
)


class EvaluationResult(Protocol):
    @property
    def disclaimer(self) -> str: ...


class GroundlineMetric[Result: EvaluationResult](BaseMetric):
    """A DeepEval metric that runs one of groundline's evaluators.

    A subclass sets `metric_name` and implements `_detect`, `_detect_async`
    and `_outcome`.
    """

    metric_name: ClassVar[str]
    """The metric's name in DeepEval's report and cache."""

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
    # and the omission and commission metrics have the same settings, so each
    # needs its own name for the two not to reuse each other's results. Pyright
    # flags this override because DeepEval types `__name__` as the literal
    # "Base Metric". Every metric with its own name differs from it.
    @property
    def __name__(self) -> str:  # pyright: ignore[reportIncompatibleMethodOverride]
        return self.metric_name

    # DeepEval's cache reuses a saved result when the test case, the metric's
    # name and a fixed list of its settings all match. None of those settings
    # holds the server or the source field, so a cached rerun against another
    # groundline deployment, or with another `source_field`, would reuse the
    # old result without sending a request. `evaluation_model` is one of those
    # settings, so it holds both. It's built each
    # time DeepEval reads it, so it follows a changed `GROUNDLINE_API_URL`.
    # DeepEval also shows it in its report.
    @property
    def evaluation_model(self) -> str:  # pyright: ignore[reportIncompatibleVariableOverride]
        """Where the evaluation runs and which field the source comes from."""
        source = self.source_field or "auto"
        return f"groundline at {server_label(self.api_url)}, source: {source}"

    # DeepEval sets `evaluation_model` when it restores a cached result, to the
    # value saved with it. The cache matched that value to this one, and the
    # label always follows the metric's settings, so the assignment is ignored.
    @evaluation_model.setter
    def evaluation_model(self, value: Any) -> None:  # pyright: ignore[reportIncompatibleVariableOverride]
        pass

    def _detect(self, source: str, summary: str) -> Result:
        """Run this metric's evaluator through the adapter."""
        raise NotImplementedError

    async def _detect_async(self, source: str, summary: str) -> Result:
        """Async version of `_detect`."""
        raise NotImplementedError

    def _outcome(self, result: Result) -> Outcome:
        """Turn this metric's result into DeepEval's pass or fail, score and reason."""
        raise NotImplementedError

    def measure(self, test_case: LLMTestCase, *args: Any, **kwargs: Any) -> float:
        self._clear()
        source = choose_source(test_case, self.source_field)
        result = self._detect(source.text, choose_summary(test_case))
        return self._record(source, result)

    async def a_measure(
        self, test_case: LLMTestCase, *args: Any, **kwargs: Any
    ) -> float:
        self._clear()
        source = choose_source(test_case, self.source_field)
        result = await self._detect_async(source.text, choose_summary(test_case))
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

    def _record(self, source: ChosenSource, result: Result) -> float:
        outcome = self._outcome(result)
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
