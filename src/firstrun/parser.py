"""Turn a README into an ordered list of shell commands.

Only fenced code blocks are considered. Each command becomes its own `Step`,
carrying the heading it appeared under and its line number in the README, so
reports can point straight at the sentence that needs fixing.
"""

from __future__ import annotations

import re
from collections.abc import Collection
from pathlib import Path
from typing import NamedTuple

from markdown_it import MarkdownIt

from .models import Step

UNSECTIONED = "Unsectioned"

# Fence languages that hold shell commands. An empty language is handled
# separately: an untagged block only counts if its lines start with "$ ".
SHELL_LANGUAGES = frozenset(
    {
        "bash", "sh", "shell", "zsh", "console",
        "shell-session", "shellsession", "terminal", "sh-session", "bash-session",
    }
)  # fmt: skip

# Languages whose blocks show a terminal session: only the "$ " lines are commands.
_SESSION_LANGUAGES = frozenset(
    {"console", "shell-session", "shellsession", "terminal", "sh-session", "bash-session"}
)

# An untagged block with no "$ " prompts still counts if every line starts with
# one of these programs (a README that just writes `npm install` in a bare fence).
_KNOWN_COMMANDS = frozenset(
    {
        "npm", "npx", "yarn", "pnpm", "bun", "node", "deno",
        "pip", "pip3", "python", "python3", "uv", "poetry", "pipenv", "pdm", "pytest",
        "cargo", "rustup", "go", "make", "cmake", "mvn", "gradle", "dotnet",
        "git", "docker", "docker-compose", "brew", "apt", "apt-get",
        "bundle", "gem", "rails", "composer", "cd", "mkdir", "cp", "export", "source",
        "curl", "wget", "just", "flutter",
    }
)  # fmt: skip

# Code under these headings shows what a command prints, not what to type.
OUTPUT_SECTIONS = frozenset({"output", "example output", "response"})

PROMPT = "$ "

# Lines that begin like this are sample output pasted into a shell block.
_OUTPUT_PREFIXES = ("added ", "removed ", "found ", "successfully ", "listening on ", "usage:")

_HEREDOC = re.compile(r"(?<!<)<<-?\s*['\"]?(\w+)['\"]?")
_STRICT_PLACEHOLDER = re.compile(r"<your[-_ ][^>]*>", re.IGNORECASE)
_UPPERCASE_PLACEHOLDER = re.compile(r"\bYOUR_[A-Z0-9_]+\b")  # case-sensitive on purpose
# `<TAB>`, `<API_KEY>`: all capitals between angle brackets. Key names in shell
# completion examples and values the reader fills in look like this.
_ANGLE_UPPERCASE_PLACEHOLDER = re.compile(r"<[A-Z][A-Z0-9_-]{1,}>")
# `<project-name>`, `<path_to_file>`: lowercase words joined by - or _.
_ANGLE_COMPOUND_PLACEHOLDER = re.compile(r"<[a-z][a-z0-9]*(?:[-_][a-z0-9]+)+>")
# `<username>`, `<url>`: a single lowercase word, only for names that are clearly slots.
_ANGLE_WORD_PLACEHOLDER = re.compile(
    r"<(?:name|username|user|password|token|key|url|path|file|filename|dir|directory|repo"
    r"|project|branch|host|hostname|port|id|tag|image|email|package|version)>"
)
# `{source_file_or_directory}` or `{{ name }}`: template slots, but never `${var}`.
_CURLY_PLACEHOLDER = re.compile(r"(?<![$\w])\{[a-z][a-z0-9]*(?:[-_][a-z0-9]+)+\}")
_TEMPLATE_PLACEHOLDER = re.compile(r"\{\{\s*[\w.-]+\s*\}\}")
_PLACEHOLDER_PATTERNS = (
    _STRICT_PLACEHOLDER,
    _UPPERCASE_PLACEHOLDER,
    _ANGLE_UPPERCASE_PLACEHOLDER,
    _ANGLE_COMPOUND_PLACEHOLDER,
    _ANGLE_WORD_PLACEHOLDER,
    _CURLY_PLACEHOLDER,
    _TEMPLATE_PLACEHOLDER,
)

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

    Examples: `<your-api-key>`, `YOUR_TOKEN`, `<TAB>`, `<project-name>` or
    `{source_file_or_directory}`. Running these would only produce a misleading
    failure, so they are reported as skipped instead.
    """
    return any(pattern.search(command) for pattern in _PLACEHOLDER_PATTERNS)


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
    shown_files: set[str] = set()  # files the README only displays, such as a main.go listing
    shown_extensions: set[str] = set()  # file types of code blocks that might hold such files
    last_prose = ""

    # Tokens arrive in document order, so the most recent heading we passed is
    # by definition the nearest one above the next code block.
    for index, token in enumerate(tokens):
        if token.type == "heading_open":
            section = tokens[index + 1].content.strip()
            last_prose = ""
        elif token.type == "inline" and tokens[index - 1].type == "paragraph_open":
            last_prose = token.content
        elif token.type == "fence" and section.lower() not in OUTPUT_SECTIONS:
            new_steps = _steps_from_fence(token.info, token.content, token.map, section)
            if new_steps:
                for step in new_steps:
                    step.readme_files = _files_used_by(step.command, shown_files, shown_extensions)
                steps.extend(new_steps)
            elif not _is_shell_fence(token.info):
                shown_files.update(_filenames_shown_by(token.info, token.content, last_prose))
                shown_extensions.update(_LANGUAGE_EXTENSIONS.get(_fence_language(token.info), ()))
            last_prose = ""
        elif token.type == "code_block" and section.lower() not in OUTPUT_SECTIONS:
            # An indented block has no fence line, so its first line is `map[0] + 1`.
            fake_map = [token.map[0] - 1, token.map[1]] if token.map else None
            steps.extend(_steps_from_fence("", token.content, fake_map, section))
    return steps


# `# app.py`, `// main.go`, `<!-- index.html -->`, `-- schema.sql` on a block's first line.
_FILENAME_COMMENT = re.compile(
    r"^\s*(?:#|//|--|/\*|<!--)\s*(?:file(?:name)?\s*:\s*)?([\w][\w./-]*\.\w{1,6})\s*(?:\*/|-->)?\s*$",
    re.IGNORECASE,
)
_FENCE_TITLE = re.compile(r"""(?:title|file(?:name)?)\s*=\s*["']?([\w][\w./-]*\.\w{1,6})""")
_PROSE_FILE = re.compile(r"`([\w][\w./-]*\.\w{1,6})`")
_CREATES_FILE = re.compile(r"\b(?:creat\w*|sav\w*|writ\w*|add|put|make|new|file)\b", re.IGNORECASE)


def _is_shell_fence(info: str) -> bool:
    return _fence_language(info) in SHELL_LANGUAGES or not _fence_language(info)


def _fence_language(info: str) -> str:
    cleaned = info.strip().lstrip("{.").lower()
    return re.split(r"[\s{},:=]", cleaned, maxsplit=1)[0]


def _filenames_shown_by(info: str, content: str, preceding_prose: str) -> set[str]:
    """Names of files that a non-shell code block shows the reader how to create."""
    found: set[str] = set()
    title = _FENCE_TITLE.search(info)
    if title:
        found.add(title.group(1))
    lines = content.splitlines()
    comment = _FILENAME_COMMENT.match(lines[0]) if lines else None
    if comment:
        found.add(comment.group(1))
    if not found and _CREATES_FILE.search(preceding_prose):
        names = set(_PROSE_FILE.findall(preceding_prose))
        if len(names) == 1:  # with several names we cannot tell which one this block is
            found |= names
    return {name.removeprefix("./") for name in found}


def _files_used_by(
    command: str, shown_files: set[str], shown_extensions: Collection[str] = ()
) -> tuple[str, ...]:
    """Which README-only files does `command` refer to (by path, module name or type)?

    A file counts if the README showed it by name, or if the command names a file of a
    type (`.go`, `.py`, ...) that an earlier code block in that language could hold.
    The runner only skips the step when the file is really missing from the checkout.
    """
    if not shown_files and not shown_extensions:
        return ()
    words = {
        word.removeprefix("./")
        for word in re.findall(r"[\w./:-]+", command)
        if "://" not in word and not word.startswith("-")
    }
    words |= {word.split(":")[0] for word in words}
    found = {name for name in shown_files if name in words or Path(name).stem in words}
    found |= {word for word in words if word.endswith(tuple(shown_extensions)) and "." in word[1:]}
    return tuple(sorted(found))


def _steps_from_fence(
    info: str, content: str, source_map: list[int] | None, section: str
) -> list[Step]:
    language = _fence_language(info)
    if language and language not in SHELL_LANGUAGES:
        return []

    # `source_map[0]` is the zero-based line of the opening fence, so the first
    # line of code is one-based line `source_map[0] + 2`.
    first_code_line = (source_map[0] + 2) if source_map else 1
    numbered = list(enumerate(content.splitlines(), start=first_code_line))

    if language in _SESSION_LANGUAGES or not language:
        prompted = _lines_after_prompts(numbered)
        if prompted:
            numbered = prompted
        elif not language and _looks_like_commands(numbered):
            pass  # an untagged block of bare commands: use every line
        else:
            return []  # not a command list
    else:
        numbered = [(number, text.removeprefix(PROMPT)) for number, text in numbered]

    commands = _group_into_commands(numbered)
    return [
        Step(command, section, line)
        for line, command in commands
        if not command.lower().startswith(_OUTPUT_PREFIXES)
    ]


def _looks_like_commands(numbered: list[tuple[int, str]]) -> bool:
    """True if every command line of an untagged block starts with a well-known program."""
    seen = False
    continuing = False
    for _, text in numbered:
        stripped = text.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if not continuing:
            first = stripped.split()[0]
            if first not in _KNOWN_COMMANDS and not first.startswith("./"):
                return False
            seen = True
        continuing = stripped.endswith("\\")
    return seen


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


# A code block in one of these languages usually holds the file a later command runs.
_LANGUAGE_EXTENSIONS = {
    "go": (".go",), "golang": (".go",), "python": (".py",), "py": (".py",),
    "javascript": (".js", ".mjs"), "js": (".js", ".mjs"), "typescript": (".ts",), "ts": (".ts",),
    "rust": (".rs",), "rs": (".rs",), "java": (".java",), "ruby": (".rb",), "rb": (".rb",),
    "php": (".php",),
}  # fmt: skip

_LEADING_OPERATORS = ("|", "&&", "||")


def _group_into_commands(numbered: list[tuple[int, str]]) -> list[tuple[int, str]]:
    """Join physical lines into logical commands.

    Lines are glued together when the shell would treat them as one command:
    a trailing backslash, a quoted string that is still open, an unclosed
    bracket, function body or `if`/`case`/`for`/`while` block, a trailing `|`,
    `&&` or `||`, or the body of a here-document. A line that *starts* with one
    of those operators continues the previous command. Blank lines and
    comment-only lines between commands are dropped.
    """
    commands: list[tuple[int, str]] = []
    pending: list[str] = []
    start_line = 0
    heredoc_end: str | None = None

    for line_number, text in numbered:
        if heredoc_end is None and not pending:
            if not text.strip() or text.lstrip().startswith("#"):
                continue
            if commands and text.lstrip().startswith(_LEADING_OPERATORS):
                first_line, previous = commands.pop()
                commands.append((first_line, f"{previous} {text.strip()}"))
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
    return last_line.rstrip().endswith("\\") or _is_incomplete("\n".join(pending))


_COMPOUND_OPENERS = frozenset({"if", "case", "for", "while", "until", "select"})
_COMPOUND_CLOSERS = {"fi": "if", "esac": "case", "done": None}  # `done` closes any loop
_LOOP_WORDS = frozenset({"for", "while", "until", "select"})
# After one of these words, the next word is again at the start of a command.
_COMMAND_START_WORDS = frozenset(
    {"then", "do", "else", "elif", "if", "while", "until", "!", "time", "{"}
)


def _is_incomplete(text: str) -> bool:
    """Would a shell wait for more input after `text`?

    Pure Python, so it works on Windows where there is no bash to ask. It tracks
    quotes, `(`/`)`, `${`/`}`, function-body braces, compound keywords and a
    trailing `|`, `&&` or `||`. Anything it does not understand counts as complete.
    """
    quote: str | None = None
    paren_depth = 0
    open_braces: list[str] = []  # "param" for `${`, "block" for a standalone `{`
    compounds: list[str] = []
    word = ""
    command_start = True
    last_operator = False  # the last thing seen was `|`, `&&` or `||`
    index, length = 0, len(text)

    def end_word() -> None:
        nonlocal word, command_start, last_operator
        if not word:
            return
        keyword_ok = command_start
        if keyword_ok and word in _COMPOUND_OPENERS:
            compounds.append(word)
        elif keyword_ok and word in _COMPOUND_CLOSERS and compounds:
            compounds.pop()
        elif keyword_ok and word == "{":
            open_braces.append("block")
        elif keyword_ok and word == "}" and open_braces and open_braces[-1] == "block":
            open_braces.pop()
        command_start = word in _COMMAND_START_WORDS
        last_operator = False
        word = ""

    while index < length:
        char = text[index]
        if quote:
            if char == "\\" and quote == '"' and index + 1 < length:
                index += 2
                continue
            if char == quote:
                quote = None
            index += 1
            continue
        if char == "\\":
            if index + 1 >= length:
                return True  # a dangling backslash continues onto the next line
            word += text[index : index + 2]
            index += 2
            continue
        if char in "'\"`":
            quote = char
            word += char
        elif char == "#" and not word:
            while index < length and text[index] != "\n":
                index += 1
            continue
        elif char in " \t":
            end_word()
        elif char in "\n;":
            end_word()
            command_start = True
            if char == ";":
                last_operator = False
        elif char in "|&":
            end_word()
            doubled = text[index : index + 2] in ("||", "&&")
            if char == "|" or doubled:
                last_operator = True
            command_start = True
            index += 2 if doubled else 1
            continue
        elif char == "(":
            paren_depth += 1  # `(`, `$(`, `<(` and the `()` of `name()` all open a group
            end_word()
            command_start = True
        elif char == ")":
            paren_depth = max(0, paren_depth - 1)  # a bare `)` ends a `case` pattern
            end_word()
        elif char == "{" and word.endswith("$"):
            open_braces.append("param")
            word += char
        elif char == "}" and open_braces and open_braces[-1] == "param":
            open_braces.pop()
            word += char
        else:
            word += char
        index += 1
    if quote:
        return True
    end_word()
    if last_operator:
        return True
    return bool(paren_depth or open_braces or compounds)


def _finish(lines: list[str]) -> str:
    """Build the final command text from its physical lines."""
    text = "\n".join(lines).strip()
    if _HEREDOC.search(lines[0]):
        return text  # a here-document body must be passed to the shell untouched
    return re.sub(r"\s*\\\n\s*", " ", text)
