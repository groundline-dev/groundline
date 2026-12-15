"""Built-in evaluator configurations, shipped inside the package.

Each `.yaml` file here is the configuration of a built-in evaluator. Its measured
results only hold while it and its profile are unchanged;
`groundline_core._evaluate` reports whether a run used one unchanged.
"""

from pathlib import Path

from groundline_core._core.config import (
    EvaluatorConfig,
    EvaluatorConfigError,
    load_evaluator_config,
)

BUILTIN_DIR = Path(__file__).parent


def _builtin_files() -> dict[str, Path]:
    """Each built-in evaluator's configuration file, by evaluator name."""
    return {p.stem: p for p in BUILTIN_DIR.glob("*.yaml")}


def builtin_evaluators() -> list[str]:
    return sorted(_builtin_files())


def load_builtin_config(name: str) -> EvaluatorConfig:
    # The path comes from the shipped files, never from `name`, which the API
    # takes from a request.
    path = _builtin_files().get(name)
    if path is None:
        raise EvaluatorConfigError(
            [
                f"no built-in evaluator '{name}' "
                f"(built in: {', '.join(builtin_evaluators())})"
            ]
        )
    return load_evaluator_config(path)
