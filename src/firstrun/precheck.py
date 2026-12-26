"""Cheap static checks on the README that need no command execution."""

from __future__ import annotations

import re
from collections.abc import Sequence
from pathlib import Path

from .classifier import simple_commands
from .models import Step
from .parser import prerequisites_text, readme_headings
from .runtimes import detect_runtime

_SETUP_HEADING = re.compile(
    r"install|setup|set up|getting started|quick ?start|usage|run|build|develop|locally"
    r"|contribut|tutorial|example|how to|first steps|get started",
    re.IGNORECASE,
)

_RUNTIME_WORDS = {
    "node": r"node(?:\.?js)?",
    "python": r"python",
    "go": r"go(?:lang)?",
    "rust": r"rust|cargo",
}
_RUNTIME_LABELS = {"node": "Node.js", "python": "Python", "go": "Go", "rust": "Rust"}

# Commands whose first path argument must already exist in the repository.
_FILE_READING_COMMANDS = frozenset({"cp", "mv", "cat"})

# Paths a README command is expected to create itself.
_GENERATED_PREFIXES = (".venv", "venv", "node_modules", "dist", "build", "target")


def precheck(repo: Path, readme: str, steps: Sequence[Step]) -> list[str]:
    """Warnings about the README that do not depend on running anything."""
    return [
        *_check_setup_section(readme),
        *_check_referenced_files(repo, steps),
        *_check_runtime_documented(repo, readme),
    ]


def _check_setup_section(readme: str) -> list[str]:
    if any(_SETUP_HEADING.search(heading.title) for heading in readme_headings(readme)):
        return []
    return ["The README has no installation, setup or usage section."]


def _check_referenced_files(repo: Path, steps: Sequence[Step]) -> list[str]:
    warnings = []
    earlier_commands: list[str] = []
    for step in steps:
        # Once the README changes directory we can no longer resolve relative
        # paths statically, so stop rather than guess.
        if any(argv[0] == "cd" for argv in simple_commands(step.command)):
            break
        for path in _paths_that_must_exist(step.command):
            if (repo / path).exists() or any(path in earlier for earlier in earlier_commands):
                continue
            warnings.append(
                f"Line {step.line}: `{step.command}` refers to `{path}`, "
                "which is not in the repository."
            )
        earlier_commands.append(step.command)
    return warnings


def _paths_that_must_exist(command: str) -> list[str]:
    paths = []
    for argv in simple_commands(command):
        if argv[0] not in _FILE_READING_COMMANDS:
            continue
        operands = [word for word in argv[1:] if not word.startswith("-")]
        if not operands:
            continue
        candidate = operands[0]
        looks_generated = candidate.startswith(_GENERATED_PREFIXES)
        has_pattern = any(char in candidate for char in "*?[$")
        if not (looks_generated or has_pattern or candidate.startswith(("/", "~"))):
            paths.append(candidate)
    return paths


def _check_runtime_documented(repo: Path, readme: str) -> list[str]:
    runtime = detect_runtime(repo)
    if runtime is None:
        return []

    words = _RUNTIME_WORDS[runtime]
    prerequisites = prerequisites_text(readme)
    if prerequisites:
        documented = bool(re.search(rf"\b(?:{words})\b", prerequisites, re.IGNORECASE))
    else:
        # No Prerequisites section: accept a version statement such as "Node 20+" anywhere.
        documented = bool(re.search(rf"\b(?:{words})\b\W{{0,3}}v?\d", readme, re.IGNORECASE))

    if documented:
        return []
    return [
        f"The project uses {_RUNTIME_LABELS[runtime]}, but the README's prerequisites "
        "do not say which version is needed."
    ]
