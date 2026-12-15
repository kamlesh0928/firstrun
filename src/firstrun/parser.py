"""Turn a README into an ordered list of shell commands.

Only fenced code blocks are considered. Each command becomes its own `Step`,
carrying the heading it appeared under and its line number in the README, so
reports can point straight at the sentence that needs fixing.
"""

from __future__ import annotations

import re
import shlex
from pathlib import Path
from typing import NamedTuple

from markdown_it import MarkdownIt

from .models import Step

UNSECTIONED = "Unsectioned"

# Fence languages that hold shell commands. An empty language is handled
# separately: an untagged block only counts if its lines start with "$ ".
SHELL_LANGUAGES = frozenset({"bash", "sh", "shell", "zsh", "console"})

# Code under these headings shows what a command prints, not what to type.
OUTPUT_SECTIONS = frozenset({"output", "example output", "response"})

PROMPT = "$ "

# Lines that begin like this are sample output pasted into a shell block.
_OUTPUT_PREFIXES = ("added ", "removed ", "found ", "successfully ", "listening on ", "usage:")

_HEREDOC = re.compile(r"(?<!<)<<-?\s*['\"]?(\w+)['\"]?")
_STRICT_PLACEHOLDER = re.compile(r"<your[-_ ][^>]*>", re.IGNORECASE)
_UPPERCASE_PLACEHOLDER = re.compile(r"\bYOUR_[A-Z0-9_]+\b")  # case-sensitive on purpose

_PREREQUISITE_HEADING = re.compile(
    r"prereq|requirement|before you (?:begin|start)|what you(?:'|’)?ll need", re.IGNORECASE
)

# A quoted string that never closes is almost certainly a typo; stop gluing
# lines together after this many so one bad quote cannot swallow a whole block.
_MAX_LINES_PER_COMMAND = 50


class ReadmeFile(NamedTuple):
    """The README that was found, plus a warning if it is not fully supported."""

    path: Path
    warning: str | None


class Heading(NamedTuple):
    """One Markdown heading: `## Setup` is level 2, titled "Setup"."""

    level: int
    title: str
    line: int  # zero-based line index in the README text


def find_readme(root: Path) -> ReadmeFile:
    """Locate the README in `root`, matching the name case-insensitively."""
    by_lowercase_name = {entry.name.lower(): entry for entry in root.iterdir() if entry.is_file()}

    if "readme.md" in by_lowercase_name:
        return ReadmeFile(by_lowercase_name["readme.md"], None)

    for name in ("readme.rst", "readme"):
        if name in by_lowercase_name:
            found = by_lowercase_name[name]
            return ReadmeFile(
                found,
                f"{found.name} is not Markdown, so its code blocks may not be detected. "
                "Only README.md is fully supported.",
            )
    raise FileNotFoundError("No README.md, README.rst, or README found.")


def has_placeholder(command: str) -> bool:
    """True if the command contains text the reader is meant to replace.

    Examples: `<your-api-key>` or `YOUR_TOKEN`. Running these would only
    produce a misleading failure, so they are reported as skipped instead.
    """
    return bool(_STRICT_PLACEHOLDER.search(command) or _UPPERCASE_PLACEHOLDER.search(command))


def readme_headings(text: str) -> list[Heading]:
    """All headings in document order."""
    tokens = MarkdownIt().parse(text)
    headings = []
    for index, token in enumerate(tokens):
        if token.type == "heading_open" and token.map:
            level = int(token.tag[1:])
            headings.append(Heading(level, tokens[index + 1].content.strip(), token.map[0]))
    return headings


def prerequisites_text(text: str) -> str:
    """The body of every Prerequisites-style section, or "" if there is none.

    A section runs until the next heading of the same or a higher level.
    """
    lines = text.splitlines()
    headings = readme_headings(text)
    collected = []
    for position, heading in enumerate(headings):
        if not _PREREQUISITE_HEADING.search(heading.title):
            continue
        end = len(lines)
        for following in headings[position + 1 :]:
            if following.level <= heading.level:
                end = following.line
                break
        collected.append("\n".join(lines[heading.line + 1 : end]))
    return "\n".join(collected)


def parse_readme(text: str) -> list[Step]:
    """Extract every runnable command from the README, in order."""
    tokens = MarkdownIt().parse(text)
    section = UNSECTIONED
    steps: list[Step] = []

    # Tokens arrive in document order, so the most recent heading we passed is
    # by definition the nearest one above the next code block.
    for index, token in enumerate(tokens):
        if token.type == "heading_open":
            section = tokens[index + 1].content.strip()
        elif token.type == "fence" and section.lower() not in OUTPUT_SECTIONS:
            steps.extend(_steps_from_fence(token.info, token.content, token.map, section))
    return steps


def _steps_from_fence(
    info: str, content: str, source_map: list[int] | None, section: str
) -> list[Step]:
    words = info.strip().split()
    language = words[0].lower() if words else ""
    if language and language not in SHELL_LANGUAGES:
        return []

    # `source_map[0]` is the zero-based line of the opening fence, so the first
    # line of code is one-based line `source_map[0] + 2`.
    first_code_line = (source_map[0] + 2) if source_map else 1
    numbered = list(enumerate(content.splitlines(), start=first_code_line))

    if language == "console" or not language:
        numbered = _lines_after_prompts(numbered)
        if not numbered:
            return []  # untagged block with no "$ " lines is not a command list
    else:
        numbered = [(number, text.removeprefix(PROMPT)) for number, text in numbered]

    commands = _group_into_commands(numbered)
    return [
        Step(command, section, line)
        for line, command in commands
        if not command.lower().startswith(_OUTPUT_PREFIXES)
    ]


def _lines_after_prompts(numbered: list[tuple[int, str]]) -> list[tuple[int, str]]:
    """Keep only lines the reader types, dropping the `$ ` and any output.

    A line that follows a trailing backslash continues the previous command even
    though it carries no prompt of its own.
    """
    kept: list[tuple[int, str]] = []
    continuing = False
    for line_number, text in numbered:
        if text.startswith(PROMPT):
            kept.append((line_number, text.removeprefix(PROMPT)))
            continuing = text.rstrip().endswith("\\")
        elif continuing:
            kept.append((line_number, text))
            continuing = text.rstrip().endswith("\\")
    return kept


def _group_into_commands(numbered: list[tuple[int, str]]) -> list[tuple[int, str]]:
    """Join physical lines into logical commands.

    Lines are glued together when the shell would treat them as one command:
    a trailing backslash, a quoted string that is still open, or the body of a
    here-document. Blank lines and comment-only lines between commands are dropped.
    """
    commands: list[tuple[int, str]] = []
    pending: list[str] = []
    start_line = 0
    heredoc_end: str | None = None

    for line_number, text in numbered:
        if heredoc_end is None and not pending:
            if not text.strip() or text.lstrip().startswith("#"):
                continue
            start_line = line_number
        pending.append(text)

        if heredoc_end is not None:
            if text.strip() == heredoc_end:
                heredoc_end = None
                commands.append((start_line, _finish(pending)))
                pending = []
            continue

        heredoc = _HEREDOC.search(text)
        if heredoc:
            heredoc_end = heredoc.group(1)
        elif _continues(text, pending):
            continue
        else:
            commands.append((start_line, _finish(pending)))
            pending = []

    if pending:  # unterminated heredoc or quote: keep what we have
        commands.append((start_line, _finish(pending)))
    return commands


def _continues(last_line: str, pending: list[str]) -> bool:
    if len(pending) >= _MAX_LINES_PER_COMMAND:
        return False
    return last_line.rstrip().endswith("\\") or _has_open_quote("\n".join(pending))


def _has_open_quote(text: str) -> bool:
    try:
        # comments=True so an apostrophe in a trailing "# don't ..." is ignored.
        shlex.split(text, comments=True)
    except ValueError:
        return True
    return False


def _finish(lines: list[str]) -> str:
    """Build the final command text from its physical lines."""
    text = "\n".join(lines).strip()
    if _HEREDOC.search(lines[0]):
        return text  # a here-document body must be passed to the shell untouched
    return re.sub(r"\s*\\\n\s*", " ", text)
