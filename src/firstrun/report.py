"""Render a Report for the terminal, Markdown, or JSON."""

from __future__ import annotations

import json
import re
from pathlib import Path

from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from .errors import FirstrunError
from .models import Report, Status, StepResult

_ANSI_ESCAPES = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
_FAILURE_TAIL_LINES = 15

_STATUS_STYLES = {
    Status.PASS: "green",
    Status.FAIL: "bold red",
    Status.TIMEOUT: "bold red",
    Status.NOT_RUN: "dim",
}
_SKIPPED_STYLE = "yellow"


def make_console(*, color: bool) -> Console:
    """A console that never interprets `[brackets]` in output as styling.

    With `color=False` the output is plain text with no escape codes at all, even
    when FORCE_COLOR is set (as many CI systems do). `no_color=True` alone is not
    enough: it removes colours but keeps bold and dim styling.
    """
    if color:
        return Console(highlight=False)
    return Console(color_system=None, force_terminal=False, highlight=False)


# --------------------------------------------------------------------------
# Shared wording
# --------------------------------------------------------------------------


def summary_sentence(report: Report) -> str:
    """The headline, e.g. "8 of 12 steps passed. 3 failed. 1 skipped for safety."."""
    counts = report.counts()
    failed = counts[Status.FAIL.value] + counts[Status.TIMEOUT.value]
    sentence = (
        f"{counts[Status.PASS.value]} of {len(report.results)} steps passed. "
        f"{failed} failed. {counts[Status.SKIPPED_UNSAFE.value]} skipped for safety."
    )
    other_skips = (
        counts[Status.SKIPPED_PLACEHOLDER.value]
        + counts[Status.SKIPPED_CONFIG.value]
        + counts[Status.SKIPPED_CHECKOUT.value]
        + counts[Status.SKIPPED_OPTIONAL.value]
        + counts[Status.SKIPPED_README_FILE.value]
        + counts[Status.SKIPPED_DOCKER.value]
        + counts[Status.SKIPPED_PUBLISHED.value]
    )
    if other_skips:
        sentence += f" {other_skips} skipped for other reasons."
    if counts[Status.NOT_RUN.value]:
        sentence += f" {counts[Status.NOT_RUN.value]} not run."
    return sentence


def timing_sentence(report: Report) -> str:
    if report.time_to_first_success is None:
        first = "no step succeeded"
    else:
        first = format_duration(report.time_to_first_success)
    return (
        f"Time to first success: {first}. Total runtime: {format_duration(report.total_runtime)}."
    )


def format_duration(seconds: float) -> str:
    return f"{seconds * 1000:.0f} ms" if seconds < 1 else f"{seconds:.1f} s"


def display_command(command: str) -> str:
    """First line of a command, marked if more follow (here-documents, long scripts)."""
    first, _, rest = command.partition("\n")
    return f"{first} …" if rest else first


def _clean_output(text: str) -> str:
    return _ANSI_ESCAPES.sub("", text).strip()


def _tail(text: str, lines: int = _FAILURE_TAIL_LINES) -> str:
    return "\n".join(_clean_output(text).splitlines()[-lines:])


# --------------------------------------------------------------------------
# Terminal
# --------------------------------------------------------------------------


def render_terminal(report: Report, console: Console) -> None:
    """Print the full report. All user-controlled text goes through `Text`, never markup."""
    _print_table(report, console)
    for result in report.results:
        if result.failed:
            _print_failure(result, console)
    for warning in report.warnings:
        console.print(Text(f"Warning: {warning}", style="yellow"))

    console.print()
    console.print(Text(summary_sentence(report), style="bold"))
    console.print(Text(timing_sentence(report)))

    fixes = report.suggested_fixes()
    if fixes:
        console.print()
        console.print(Text("Suggested README fixes:", style="bold"))
        for fix in fixes:
            console.print(Text(f"- {fix}"))
    if report.kept_workspace:
        console.print(Text(f"Workspace kept at {report.kept_workspace}", style="dim"))


def _print_table(report: Report, console: Console) -> None:
    table = Table("#", "Section", "Command", "Status", "Duration")
    for number, result in enumerate(report.results, start=1):
        style = _STATUS_STYLES.get(result.status, _SKIPPED_STYLE)
        table.add_row(
            str(number),
            Text(result.step.section, overflow="fold"),
            Text(display_command(result.step.command), overflow="fold"),
            Text(result.status.value, style=style),
            format_duration(result.duration) if result.duration else "-",
        )
    console.print(table)


def _print_failure(result: StepResult, console: Console) -> None:
    body = Text()
    body.append(f"$ {display_command(result.step.command)}\n", style="bold")
    if result.reason:
        body.append(f"{result.reason}\n", style="dim")
    body.append(_tail(result.stderr or result.stdout) or "(no output)")

    for diagnosis in result.diagnoses:
        body.append(f"\n\n{diagnosis.title}\n", style="bold yellow")
        body.append(diagnosis.explanation)
        if diagnosis.readme_fix:
            body.append(f"\nFix: {diagnosis.readme_fix}", style="green")

    console.print(
        Panel(body, title=f"{result.status.value} (line {result.step.line})", title_align="left")
    )


# --------------------------------------------------------------------------
# Files
# --------------------------------------------------------------------------


def validate_report_path(path: Path) -> None:
    """Reject unsupported extensions before the (possibly long) run starts."""
    if path.suffix.lower() not in {".md", ".json"}:
        raise FirstrunError(f"Report path must end in .md or .json, got: {path}")


def write_report(report: Report, path: Path) -> None:
    """Write the report; the format follows the file extension."""
    validate_report_path(path)
    if path.suffix.lower() == ".json":
        path.write_text(json.dumps(report.to_dict(), indent=2) + "\n", encoding="utf-8")
    else:
        path.write_text(render_markdown(report), encoding="utf-8")


def render_markdown(report: Report) -> str:
    lines = [
        "# firstrun report",
        "",
        f"Source: {_code(report.source)}",
        "",
        summary_sentence(report),
        "",
        timing_sentence(report),
        "",
        "| # | Section | Command | Status | Duration |",
        "|---:|---|---|---|---:|",
    ]
    for number, result in enumerate(report.results, start=1):
        duration = format_duration(result.duration) if result.duration else "-"
        lines.append(
            f"| {number} | {_cell(result.step.section)} "
            f"| {_code(display_command(result.step.command))} "
            f"| {result.status.value} | {duration} |"
        )

    failures = [result for result in report.results if result.failed]
    if failures:
        lines += ["", "## Failures"]
        for result in failures:
            lines += _markdown_failure(result)
    if report.warnings:
        lines += ["", "## Warnings", *(f"- {warning}" for warning in report.warnings)]
    fixes = report.suggested_fixes()
    if fixes:
        lines += ["", "## Suggested README fixes", *(f"- {fix}" for fix in fixes)]
    return "\n".join(lines) + "\n"


def _markdown_failure(result: StepResult) -> list[str]:
    command = _code(display_command(result.step.command))
    lines = ["", f"### {result.status.value}: {command} (line {result.step.line})"]
    output = _tail(result.stderr or result.stdout)
    if output:
        lines += ["", "```text", output.replace("```", "'''"), "```"]
    for diagnosis in result.diagnoses:
        lines += ["", f"**{diagnosis.title}.** {diagnosis.explanation}"]
        if diagnosis.readme_fix:
            lines.append(f"Fix: {diagnosis.readme_fix}")
    return lines


def _cell(text: str) -> str:
    """Escape text for a Markdown table cell."""
    return text.replace("|", "\\|").replace("\n", " ")


def _code(text: str) -> str:
    """Inline code that survives backticks and pipes inside the text."""
    longest_run = max((len(run) for run in re.findall(r"`+", text)), default=0)
    fence = "`" * (longest_run + 1)
    return f"{fence} {_cell(text)} {fence}"
