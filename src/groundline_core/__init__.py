"""groundline: evaluates AI-written summaries against their source.

Start with `evaluate` (or `evaluate_sync`), which runs the built-in all-Opus
omission evaluator by default. Pass
`config=load_builtin_config(DEFAULT_COMMISSIONS_EVALUATOR)` to run the commission
evaluator instead. The result says whether the summary is flagged,
its score from 0 to 1, what the evaluation found, and what it cost.

When an evaluation can't finish, it raises a `GroundlineError`: a `SetupError` to fix
before trying again, an `InvalidInputError` for a source or summary that can't
be checked, or a `ModelFailureError` (a `ModelTimeoutError` when time ran out)
that a later try may get past. Exceptions from your own code pass through as
they were raised.

The names listed in `__all__`, and the documented fields of the result types,
are the public interface: they keep working across upgrades. Everything else,
including the modules whose names start with an underscore and
`EvaluationResult.run`, is internal and may change without notice.
"""

from groundline_core._core import EvaluatorConfig, ModelClient, ModelReply
from groundline_core._core.config import EvaluatorConfigError
from groundline_core._core.errors import (
    APIKeyRejectedError,
    GroundlineError,
    InvalidInputError,
    ModelFailureError,
    ModelTimeoutError,
    SetupError,
)
from groundline_core._core.profile import ProfileError
from groundline_core._evaluate import (
    DEFAULT_COMMISSIONS_EVALUATOR,
    DEFAULT_OMISSIONS_EVALUATOR,
    CommissionEvaluator,
    evaluate,
    evaluate_sync,
)
from groundline_core._evaluators.models import Severity
from groundline_core._result import (
    Counts,
    ErrorType,
    EvaluationResult,
    Finding,
    Flagging,
    Usage,
)
from groundline_core._settings import MissingAPIKeyError, SettingsError
from groundline_core.builtin_configs import builtin_evaluators, load_builtin_config

__all__ = [
    "APIKeyRejectedError",
    "GroundlineError",
    "InvalidInputError",
    "MissingAPIKeyError",
    "ModelFailureError",
    "ModelTimeoutError",
    "ProfileError",
    "SettingsError",
    "SetupError",
    "EvaluatorConfigError",
    "DEFAULT_COMMISSIONS_EVALUATOR",
    "DEFAULT_OMISSIONS_EVALUATOR",
    "Flagging",
    "CommissionEvaluator",
    "Counts",
    "EvaluationResult",
    "ErrorType",
    "Finding",
    "ModelClient",
    "ModelReply",
    "EvaluatorConfig",
    "Severity",
    "Usage",
    "builtin_evaluators",
    "evaluate",
    "evaluate_sync",
    "load_builtin_config",
]
