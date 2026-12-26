"""Data structures shared by every firstrun module."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 1

# Captured stdout/stderr is trimmed to this many characters (keeping the end,
# which is where the interesting error usually is) so reports stay small.
MAX_CAPTURED_OUTPUT = 4000


class Classification(StrEnum):
    """How risky a command is, which decides how (or whether) it is run."""

    SAFE = "SAFE"
    LONG_RUNNING = "LONG_RUNNING"
    UNSAFE = "UNSAFE"
    PREREQUISITE_CHECK = "PREREQUISITE_CHECK"


class Status(StrEnum):
    """Outcome of a step. The values are what users see in every report format."""

    PASS = "PASS"
    FAIL = "FAIL"
    TIMEOUT = "TIMEOUT"
    SKIPPED_UNSAFE = "SKIPPED (unsafe)"
    SKIPPED_PLACEHOLDER = "SKIPPED (placeholder)"
    SKIPPED_CONFIG = "SKIPPED (config)"
    SKIPPED_CHECKOUT = "SKIPPED (checkout)"
    SKIPPED_OPTIONAL = "SKIPPED (optional)"
    SKIPPED_README_FILE = "SKIPPED (file in README)"
    SKIPPED_DOCKER = "SKIPPED (docker)"
    SKIPPED_PUBLISHED = "SKIPPED (published package)"
    NOT_RUN = "NOT RUN"


FAILING_STATUSES = frozenset({Status.FAIL, Status.TIMEOUT})


@dataclass(slots=True)
class Step:
    """One command found in the README."""

    command: str
    section: str
    line: int
    classification: Classification = Classification.SAFE
    # Files that the README only shows in a non-shell code block (for example a
    # `main.go` listing) and that this command refers to.
    readme_files: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Diagnosis:
    """A likely reason a step failed, plus the README change that would help.

    `readme_fix` is None when the problem is the machine rather than the docs
    (for example a tool that the README already lists as a prerequisite).
    """

    title: str
    explanation: str
    readme_fix: str | None = None


@dataclass(slots=True)
class StepResult:
    """What happened when firstrun handled a step."""

    step: Step
    status: Status
    duration: float = 0.0
    stdout: str = ""
    stderr: str = ""
    reason: str = ""
    diagnoses: list[Diagnosis] = field(default_factory=list)

    @property
    def failed(self) -> bool:
        """True for FAIL and TIMEOUT. Skipped and not-run steps are not failures."""
        return self.status in FAILING_STATUSES

    def to_dict(self, number: int) -> dict[str, Any]:
        """A JSON-ready view of this result; `number` is its 1-based position in the report."""
        return {
            "number": number,
            "section": self.step.section,
            "line": self.step.line,
            "command": self.step.command,
            "classification": self.step.classification.value,
            "status": self.status.value,
            "reason": self.reason,
            "duration_seconds": round(self.duration, 3),
            "stdout": self.stdout,
            "stderr": self.stderr,
            "diagnoses": [
                {
                    "title": diagnosis.title,
                    "explanation": diagnosis.explanation,
                    "readme_fix": diagnosis.readme_fix,
                }
                for diagnosis in self.diagnoses
            ],
        }


@dataclass(slots=True)
class Report:
    """Everything firstrun learned about a README."""

    source: str
    results: list[StepResult]
    warnings: list[str] = field(default_factory=list)
    total_runtime: float = 0.0
    time_to_first_success: float | None = None
    kept_workspace: Path | None = None

    @property
    def has_failures(self) -> bool:
        """True if any step failed or timed out. This decides the CLI's exit code."""
        return any(result.failed for result in self.results)

    def counts(self) -> dict[str, int]:
        """Number of steps per status, including statuses that never occurred."""
        counts = {status.value: 0 for status in Status}
        for result in self.results:
            counts[result.status.value] += 1
        return counts

    def suggested_fixes(self) -> list[str]:
        """README fixes from every diagnosis, without duplicates, in order."""
        fixes = [
            diagnosis.readme_fix
            for result in self.results
            for diagnosis in result.diagnoses
            if diagnosis.readme_fix
        ]
        return list(dict.fromkeys(fixes))

    def to_dict(self) -> dict[str, Any]:
        """The full report as plain data, ready for `json.dumps`."""
        return {
            "schema_version": SCHEMA_VERSION,
            "source": self.source,
            "summary": {
                "counts": self.counts(),
                "total_runtime_seconds": round(self.total_runtime, 3),
                "time_to_first_success_seconds": (
                    None
                    if self.time_to_first_success is None
                    else round(self.time_to_first_success, 3)
                ),
            },
            "warnings": list(self.warnings),
            "suggested_readme_fixes": self.suggested_fixes(),
            "steps": [result.to_dict(i) for i, result in enumerate(self.results, start=1)],
        }
