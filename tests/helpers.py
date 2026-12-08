"""Small builders shared by several test modules."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

FIXTURES = Path(__file__).parent / "fixtures"
FENCE = "```"

_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


def strip_ansi(text: str) -> str:
    """Remove terminal escape codes, so assertions do not depend on colour settings."""
    return _ANSI.sub("", text)


def fenced(language: str, *lines: str) -> str:
    """A Markdown fenced code block containing `lines`."""
    return "\n".join([f"{FENCE}{language}", *lines, FENCE]) + "\n"


def symlink_or_skip(link: Path, target: Path) -> None:
    """Create `link` pointing at `target`, or skip the test if the OS forbids it.

    Windows only allows symlinks with Developer Mode or administrator rights.
    """
    try:
        link.symlink_to(target)
    except (OSError, NotImplementedError):
        pytest.skip("creating symlinks needs extra privileges on this system")
