"""DeepEval metrics that check summaries for omissions and commissions with the
groundline API.

Importing the package first checks that a supported DeepEval is installed. If
not, it raises an `ImportError` with the pip command that installs one.
"""

from ._compat import check_deepeval

check_deepeval()

from ._commission_metric import GroundlineCommissionMetric  # noqa: E402
from ._omission_metric import GroundlineOmissionMetric  # noqa: E402

__all__ = ["GroundlineCommissionMetric", "GroundlineOmissionMetric"]
