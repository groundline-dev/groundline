"""A DeepEval metric that checks summaries for omissions with the groundline API.

Importing the package first checks that a supported DeepEval is installed. If
not, it raises an `ImportError` with the pip command that installs one.
"""

from ._compat import check_deepeval

check_deepeval()

from ._omission_metric import GroundlineOmissionMetric  # noqa: E402

__all__ = ["GroundlineOmissionMetric"]
