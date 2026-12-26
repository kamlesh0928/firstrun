"""Command-line interface. Parsing and printing only; the work is in checker.py."""

# Unlike the other modules, this one deliberately has no
# `from __future__ import annotations`. Typer reads the type hints at runtime to
# build the command line, and keeping them as real objects avoids surprises.

import os
import shutil
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console

from . import __version__
from .checker import CheckOptions, run_check
from .errors import FirstrunError
from .models import Report, Step, StepResult
from .report import (
    display_command,
    make_console,
    render_terminal,
    validate_report_path,
    write_report,
)

EXIT_OK = 0
EXIT_STEP_FAILED = 1
EXIT_USAGE = 2
EXIT_INTERRUPTED = 130

app = typer.Typer(
    help="Verify that the setup instructions in a README work on a fresh checkout.",
    no_args_is_help=True,
    add_completion=False,
)


def _print_version(value: bool) -> None:
    if value:
        typer.echo(f"firstrun {__version__}")
        raise typer.Exit()


@app.callback()
def main(
    version: Annotated[
        bool,
        typer.Option(
            "--version",
            callback=_print_version,
            is_eager=True,
            help="Show the version and exit.",
        ),
    ] = False,
) -> None:
    """Verify that the setup instructions in a README work on a fresh checkout."""


@app.command()
def check(
    target: Annotated[str, typer.Argument(help="Local directory or git URL to check.")],
    docker: Annotated[bool, typer.Option(help="Run steps inside a Docker container.")] = False,
    timeout: Annotated[
        int | None, typer.Option(min=1, help="Seconds allowed per step (default 120).")
    ] = None,
    long_running_timeout: Annotated[
        int | None,
        typer.Option(
            "--long-running-timeout",
            min=1,
            help="Seconds a server must stay alive to count as PASS (default 15).",
        ),
    ] = None,
    unsafe: Annotated[
        bool, typer.Option("--unsafe", help="Also run steps classified as unsafe.")
    ] = False,
    yes: Annotated[
        bool, typer.Option("--yes", help="Do not ask for confirmation before unsafe steps.")
    ] = False,
    report: Annotated[
        Path | None, typer.Option("--report", help="Write a report to PATH (.md or .json).")
    ] = None,
    section: Annotated[
        str | None, typer.Option("--section", help="Only run commands under matching headings.")
    ] = None,
    keep_workdir: Annotated[
        bool,
        typer.Option("--keep-workdir", help="Keep the temporary workspace and print its path."),
    ] = False,
    no_color: Annotated[
        bool, typer.Option("--no-color", help="Disable colors. NO_COLOR is also respected.")
    ] = False,
    config: Annotated[
        Path | None, typer.Option("--config", help="Path to a firstrun.toml file.")
    ] = None,
    pass_env: Annotated[
        list[str] | None,
        typer.Option(
            "--pass-env",
            metavar="NAME",
            help="Also pass this host environment variable to steps (repeatable).",
        ),
    ] = None,
    include_optional: Annotated[
        bool,
        typer.Option("--include-optional", help="Also run steps under headings marked (optional)."),
    ] = False,
    debug: Annotated[
        bool, typer.Option("--debug", help="Show full tracebacks for unexpected errors.")
    ] = False,
) -> None:
    """Run the setup commands in TARGET's README and report which ones work.

    Exit status: 0 if every step that ran passed, 1 if any failed or timed out,
    2 for usage or environment errors.
    """
    console = make_console(color=not (no_color or os.environ.get("NO_COLOR")))

    try:
        _require_supported_platform(docker)
        if report is not None:
            validate_report_path(report)

        options = CheckOptions(
            target=target,
            docker=docker,
            timeout=timeout,
            long_running_timeout=long_running_timeout,
            allow_unsafe=unsafe,
            section=section,
            config_path=config,
            keep_workdir=keep_workdir,
            pass_env=tuple(pass_env or ()),
            include_optional=include_optional,
        )
        result = run_check(
            options, confirm_unsafe=_make_confirmation(assume_yes=yes), progress=_print_progress
        )
    except FirstrunError as error:
        typer.echo(f"firstrun: {error}", err=True)
        raise typer.Exit(EXIT_USAGE) from None
    except FileNotFoundError as error:
        typer.echo(f"firstrun: {error}", err=True)
        raise typer.Exit(EXIT_USAGE) from None
    except KeyboardInterrupt:
        typer.echo("\nfirstrun: interrupted.", err=True)
        raise typer.Exit(EXIT_INTERRUPTED) from None
    except Exception as error:
        if debug:
            raise
        typer.echo(
            f"firstrun: unexpected error: {error} (re-run with --debug for details)", err=True
        )
        raise typer.Exit(EXIT_USAGE) from None

    _finish(result, report, console)


def _finish(result: Report, report_path: Path | None, console: Console) -> None:
    render_terminal(result, console)
    if report_path is not None:
        write_report(result, report_path)
    raise typer.Exit(EXIT_STEP_FAILED if result.has_failures else EXIT_OK)


def _require_supported_platform(docker: bool) -> None:
    if os.name == "nt" and not docker:
        raise FirstrunError("native Windows is not supported yet. Use WSL, or pass --docker.")
    if docker and shutil.which("docker") is None:
        raise FirstrunError("--docker was given, but the docker command was not found.")


def _print_progress(number: int, total: int, result: StepResult) -> None:
    """One line per step on stderr, so long runs show signs of life."""
    typer.echo(
        f"[{number}/{total}] {result.status.value:<27} {display_command(result.step.command)}",
        err=True,
    )


def _make_confirmation(*, assume_yes: bool) -> Callable[[Sequence[Step]], bool]:
    """Build the callback that asks, once, whether unsafe steps may run."""

    def confirm(steps: Sequence[Step]) -> bool:
        typer.echo(
            "WARNING: --unsafe will run these commands. firstrun uses a temporary "
            "directory, which is NOT a security sandbox:",
            err=True,
        )
        for step in steps:
            typer.echo(f"  line {step.line}: {display_command(step.command)}", err=True)
        if assume_yes:
            return True
        if not sys.stdin.isatty():
            typer.echo(
                "Not an interactive terminal; pass --yes to confirm. Skipping them.", err=True
            )
            return False
        answer: str = typer.prompt("Type 'yes' to run them")
        return answer.strip().lower() == "yes"

    return confirm


if __name__ == "__main__":
    app()
