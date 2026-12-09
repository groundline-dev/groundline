"""The `groundline-core` command line.

    uv run groundline-core omissions SOURCE SUMMARY [options]
    uv run groundline-core commissions SOURCE SUMMARY [--evaluator NAME] [options]

Exit codes: 0 = evaluated and not flagged, 1 = evaluated and flagged,
2 = couldn't evaluate (bad arguments or files, invalid evaluator configuration
or profile, missing or rejected API key, a failed stage, an unwritable --json path, or
any unexpected error). Only a finished evaluation that flags the summary exits with 1.
"""

import json
import logging
import os
import textwrap
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Annotated, get_args

import platformdirs
import typer

from groundline_core._core import (
    FileCache,
    GroundlineError,
    InvalidInputError,
    ModelClient,
    ModelFailureError,
    file_line,
    load_evaluator_config,
    load_profile,
    redact_keys,
    summarize_usage,
)
from groundline_core._core.file_problems import os_reason, read_text
from groundline_core._disclaimer import SHORT_DISCLAIMER
from groundline_core._evaluate import (
    DEFAULT_COMMISSIONS_EVALUATOR,
    DEFAULT_OMISSIONS_EVALUATOR,
    CommissionEvaluator,
    EvaluationResult,
    evaluate_sync,
)
from groundline_core._evaluators.commissions import report as commissions_report
from groundline_core._evaluators.omissions import report as omissions_report
from groundline_core._evaluators.report import result_json, usage_text
from groundline_core._findings import DETECTION_NAMES, detects_of
from groundline_core._result import ErrorType
from groundline_core._settings import ENV_FILE
from groundline_core.builtin_configs import load_builtin_config
from groundline_core.command import EXIT_ERROR, EXIT_FLAGGED, EXIT_NOT_FLAGGED
from groundline_core.keys_cli import app as keys_app

app = typer.Typer(
    help="Evaluate AI-written summaries against their source.",
    epilog=SHORT_DISCLAIMER,
    no_args_is_help=True,
    pretty_exceptions_enable=False,
)
app.add_typer(keys_app, name="keys")

REPORT_WIDTH = 80
"""The width the disclaimer under a report is wrapped to."""

CACHE_WARNING = (
    "warning: caching is on. The cache stores sources, summaries and the facts "
    "taken from them in {path}, so don't use it with sensitive data."
)


def make_client() -> ModelClient | None:
    """The model client to use; None means the default Anthropic client.
    Tests replace this with a scripted fake."""
    return None


def cache_dir() -> Path:
    """Outside the repo: the platform cache folder, or GROUNDLINE_CACHE_DIR."""
    override = os.environ.get("GROUNDLINE_CACHE_DIR")
    return (
        Path(override) if override else Path(platformdirs.user_cache_dir("groundline"))
    )


@app.callback()
def main() -> None:
    """Evaluate AI-written summaries against their source."""


# The arguments and options every detection command takes.

SourceArg = Annotated[
    Path,
    typer.Argument(
        exists=True, dir_okay=False, help="The source, e.g. a consultation transcript."
    ),
]
SummaryArg = Annotated[
    Path,
    typer.Argument(
        exists=True,
        dir_okay=False,
        help="The summary to evaluate, e.g. a clinical note.",
    ),
]
OmissionsConfigOpt = Annotated[
    Path | None,
    typer.Option(
        "--config",
        exists=True,
        dir_okay=False,
        help=(
            "An evaluator configuration file to run instead of the built-in "
            f"{DEFAULT_OMISSIONS_EVALUATOR}."
        ),
    ),
]
CommissionsConfigOpt = Annotated[
    Path | None,
    typer.Option(
        "--config",
        exists=True,
        dir_okay=False,
        help="An evaluator configuration file to run instead of a built-in evaluator.",
    ),
]
COMMISSION_EVALUATORS: tuple[str, ...] = get_args(CommissionEvaluator)
CommissionsEvaluatorOpt = Annotated[
    str | None,
    typer.Option(
        metavar="<name>",
        help=(
            "Which built-in evaluator to run: "
            + " or ".join(
                f"{name} (the default)"
                if name == DEFAULT_COMMISSIONS_EVALUATOR
                else name
                for name in COMMISSION_EVALUATORS
            )
            + ". The lean evaluator isn't confirmed to its pre-registered standard "
            "(see the README)."
        ),
        show_default=False,
    ),
]
ProfileOpt = Annotated[
    Path | None,
    typer.Option(
        exists=True,
        file_okay=False,
        help="A domain profile folder, instead of the evaluator's built-in one.",
    ),
]
CacheOpt = Annotated[
    bool,
    typer.Option("--cache", help="Cache each stage's output (not for sensitive data)."),
]
JsonOpt = Annotated[
    Path | None,
    typer.Option(
        "--json", help="Also write the full result as JSON (includes source text)."
    ),
]


@dataclass(frozen=True)
class DetectionCommand:
    """What differs between the detection commands: the built-in evaluator they run,
    which kind of detection a configuration must perform, and how the report is
    written."""

    evaluator: str
    detects: ErrorType
    render: Callable[..., str]


OMISSIONS = DetectionCommand(
    DEFAULT_OMISSIONS_EVALUATOR, "omissions", omissions_report.render_report
)
COMMISSIONS = DetectionCommand(
    DEFAULT_COMMISSIONS_EVALUATOR, "commissions", commissions_report.render_report
)


@app.command(epilog=SHORT_DISCLAIMER)
def omissions(
    source: SourceArg,
    summary: SummaryArg,
    config_file: OmissionsConfigOpt = None,
    profile: ProfileOpt = None,
    cache: CacheOpt = False,
    json_path: JsonOpt = None,
) -> None:
    """Find the facts a summary leaves out, and whether to flag it."""
    _finish(
        lambda: _run_detection(
            OMISSIONS, source, summary, config_file, profile, cache, json_path
        )
    )


@app.command(epilog=SHORT_DISCLAIMER)
def commissions(
    source: SourceArg,
    summary: SummaryArg,
    evaluator: CommissionsEvaluatorOpt = None,
    config_file: CommissionsConfigOpt = None,
    profile: ProfileOpt = None,
    cache: CacheOpt = False,
    json_path: JsonOpt = None,
) -> None:
    """Find the claims in a summary that the source doesn't support, and whether
    to flag it."""
    _finish(
        lambda: _run_detection(
            _commissions_command(evaluator, config_file),
            source,
            summary,
            config_file,
            profile,
            cache,
            json_path,
        )
    )


class UsageError(Exception):
    """A mistake in how the command was run, such as two options that can't go
    together. The message says how to run it instead. Only the CLI raises it,
    so it isn't a `GroundlineError`."""


class JSONWriteError(Exception):
    """The `--json` file couldn't be written. The evaluation itself finished, and its
    report has already been printed. The message names the file; `path` is its
    full path, which the CLI prints on a `File:` line of its own."""

    def __init__(self, message: str, *, path: Path) -> None:
        super().__init__(message)
        self.path = path.absolute()


def _commissions_command(
    evaluator: str | None, config_file: Path | None
) -> DetectionCommand:
    """The commission command with the built-in evaluator the caller chose, if any.
    Raises before anything runs if it is unknown or comes with a configuration
    file."""
    if evaluator is None:
        return COMMISSIONS
    if config_file:
        raise UsageError(
            "use --evaluator or --config, not both: "
            "an evaluator configuration file replaces the built-in evaluator."
        )
    if evaluator not in COMMISSION_EVALUATORS:
        raise UsageError(
            f"unknown evaluator '{evaluator}'. "
            f"Use {' or '.join(COMMISSION_EVALUATORS)}."
        )
    return replace(COMMISSIONS, evaluator=evaluator)


class _WarningLines(logging.Handler):
    """Prints groundline's own warning log records, such as a cache that can't
    be written, the way the CLI prints its own warnings."""

    def __init__(self) -> None:
        super().__init__(logging.WARNING)

    def emit(self, record: logging.LogRecord) -> None:
        typer.echo(f"warning: {record.getMessage()}", err=True)


def _finish(run: Callable[[], int]) -> None:
    """Run an evaluation and exit with its code. Every error becomes exit code 2:
    exit code 1 means "flagged", so nothing else may end with it, not even a
    bug. Python's own exit code for an uncaught error is 1."""
    library_logs = logging.getLogger("groundline")
    handler = _WarningLines()
    library_logs.addHandler(handler)
    try:
        code = _exit_code(run)
    finally:
        library_logs.removeHandler(handler)
    raise typer.Exit(code)


def _exit_code(run: Callable[[], int]) -> int:
    """The evaluation's exit code, or EXIT_ERROR after printing what stopped it."""
    try:
        return run()
    except (GroundlineError, UsageError, JSONWriteError) as error:
        # Every message is redacted here, including the CLI's own errors, which
        # can quote a name from a config file; file_line redacts its own line.
        # SetupError and JSONWriteError carry the full path of the file at
        # fault; the others have none. A --json file was never written, so it
        # isn't marked "(not found)".
        path: Path | None = getattr(error, "path", None)
        file = file_line(path, note_missing=not isinstance(error, JSONWriteError))
        typer.echo(f"error: {redact_keys(str(error))}{file}", err=True)
        if isinstance(error, ModelFailureError) and error.calls:
            cost = usage_text(summarize_usage(error.calls))
            typer.echo(f"  Recorded cost before stopping: {cost}", err=True)
    except Exception as error:
        # Only the type: a bug's message is text groundline didn't write, such as
        # a pydantic error quoting the model's reply, which can repeat the source.
        typer.echo(
            f"error: unexpected {type(error).__name__}\n"
            "  This is a bug in groundline; please report it.",
            err=True,
        )
    return EXIT_ERROR


def _run_detection(
    command: DetectionCommand,
    source: Path,
    summary: Path,
    config_file: Path | None,
    profile: Path | None,
    cache: bool,
    json_path: Path | None,
) -> int:
    """Run the detection, print the report, and return the exit code."""
    config = (
        load_evaluator_config(config_file)
        if config_file
        else load_builtin_config(command.evaluator)
    )
    detects = detects_of(config)
    if detects != command.detects:
        raise UsageError(
            f"evaluator configuration '{config.name}' performs "
            f"{DETECTION_NAMES[detects]}: "
            f"run it with groundline-core {detects}"
        )
    domain = load_profile(profile) if profile else None

    stage_cache = None
    if cache:
        stage_cache = FileCache(cache_dir())
        typer.echo(CACHE_WARNING.format(path=stage_cache.root), err=True)

    started = time.perf_counter()
    result = evaluate_sync(
        _input_text(source),
        _input_text(summary),
        config=config,
        profile=domain,
        cache=stage_cache,
        client=make_client(),
        env_file=ENV_FILE,
    )
    seconds = time.perf_counter() - started

    typer.echo(
        command.render(
            result, source=source.name, summary=summary.name, seconds=seconds
        )
    )
    # Keep links whole: no breaks at hyphens or inside long words.
    disclaimer = textwrap.fill(
        result.disclaimer,
        width=REPORT_WIDTH,
        break_on_hyphens=False,
        break_long_words=False,
    )
    typer.echo(f"\n{disclaimer}")
    if json_path:
        _write_json(json_path, result)
    return EXIT_FLAGGED if result.flagged else EXIT_NOT_FLAGGED


def _input_text(path: Path) -> str:
    """A source or summary file's text. One that can't be read is invalid input,
    named by its file name only, as every groundline error message is."""
    return read_text(path, InvalidInputError)


def _write_json(path: Path, result: EvaluationResult) -> None:
    try:
        path.write_text(json.dumps(result_json(result), indent=2) + "\n")
    except OSError as error:
        raise JSONWriteError(
            f"couldn't write the JSON result to {path.name}: {os_reason(error)}",
            path=path,
        ) from None
