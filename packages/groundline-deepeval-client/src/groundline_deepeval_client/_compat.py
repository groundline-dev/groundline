"""Checks on import that a supported DeepEval is installed.

DeepEval isn't one of the package's dependencies (see pyproject.toml), so pip
never checks its version. This check does instead.
"""

import importlib.metadata
import re

OLDEST_SUPPORTED = (3, 7)
FIRST_UNSUPPORTED = (5, 0)
INSTALL_COMMAND = 'pip install "deepeval>=3.7,<5"'


def check_deepeval_version(version: str) -> None:
    """Raise an `ImportError` naming `version` unless it's 3.7 or later, below 5.

    Only the major and minor numbers are compared, so a pre-release such as 5.0.0b1
    counts as 5.0 and is refused.
    """
    match = re.match(r"(\d+)\.(\d+)", version)
    major_minor = (int(match[1]), int(match[2])) if match else None
    if major_minor is None or not OLDEST_SUPPORTED <= major_minor < FIRST_UNSUPPORTED:
        raise ImportError(
            "groundline-deepeval-client works with DeepEval 3.7 or later, below 5, "
            f"and DeepEval {version} is installed. To install a supported "
            f"version, run: {INSTALL_COMMAND}"
        )


def check_deepeval() -> None:
    """Raise an `ImportError` if DeepEval is missing or its version unsupported."""
    try:
        version = importlib.metadata.version("deepeval")
    except importlib.metadata.PackageNotFoundError:
        raise ImportError(
            "groundline-deepeval-client needs DeepEval, which isn't installed. "
            f"To install it, run: {INSTALL_COMMAND}"
        ) from None
    check_deepeval_version(version)
