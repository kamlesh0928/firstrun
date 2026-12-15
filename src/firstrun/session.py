"""Carry shell state (directory, variables, virtualenv) from one step to the next.

Every README step runs in its own shell process, but a README is written as if
it were one terminal session: `cd backend` is meant to affect the lines after
it, and so is `source .venv/bin/activate`. Without this module those steps would
"pass" while doing nothing, and the following steps would fail for the wrong reason.

firstrun therefore handles these state-changing commands itself and applies the
result to every later step. There are two routes:

* A step that is *only* a state change (`cd backend`) is handled directly by
  `Session.apply`, without starting a shell.
* A step that mixes work and state (`python -m venv .venv && source
  .venv/bin/activate`) has to run in a real shell first. Once it succeeds,
  `Session.record_success` replays its state-changing parts, so the activation
  is not lost when that shell exits.
"""

from __future__ import annotations

import os
import re
import shlex
from collections.abc import Mapping
from pathlib import Path
from typing import NamedTuple

_ENV_ASSIGNMENT = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)=(.*)$")
_DYNAMIC_VALUE_CHARS = ("$", "`", "(", ")", "&", ";", "|")

# Characters that only ever appear in shell operators (`&&`, `|`, `>`, `(`, ...).
# A token made purely of these is an operator, never a word.
_OPERATOR_CHARACTERS = frozenset("();<>|&")

# The only operators `record_success` follows. Both run the next command in the
# same shell, so a `cd` or `source` on either side behaves like a typed command.
# Pipes, `||`, subshells and redirections change the picture, so we do not guess.
_SEQUENCE_OPERATORS = frozenset({"&&", ";"})

# `git clone` options that consume the following word as their value.
_CLONE_OPTIONS_WITH_VALUE = frozenset(
    {"-b", "--branch", "--depth", "-o", "--origin", "-c", "--config", "--reference",
     "-j", "--jobs", "--filter", "--template", "--separate-git-dir"}
)  # fmt: skip

# Matches `git clone <args> [&& cd <dir>] [&& <rest>]` as a whole command.
_CLONE_PREFIX = re.compile(
    r"""
    ^\s*git\s+clone\s+(?P<args>[^&;|\n]+?)\s*
    (?:&&\s*cd\s+(?P<cd>[^\s&;|]+)\s*)?
    (?:&&\s*(?P<rest>.+))?$
    """,
    re.VERBOSE | re.DOTALL,
)


def _sequential_commands(command: str) -> list[list[str]] | None:
    """Split a plain chain such as `a && b; c` into the arguments of each part.

    Returns None for anything more complicated: pipes, `||`, subshells,
    redirections, here-documents and multi-line scripts. `(cd build && make)`
    is the classic trap: the `cd` there does *not* outlive the parentheses, so
    treating it as a normal `cd` would send every later step to the wrong place.
    """
    if "\n" in command:
        return None

    lexer = shlex.shlex(command, posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    try:
        tokens = list(lexer)
    except ValueError:  # unbalanced quotes
        return None

    parts: list[list[str]] = [[]]
    for token in tokens:
        if token in _SEQUENCE_OPERATORS:
            parts.append([])
        elif set(token) <= _OPERATOR_CHARACTERS:
            return None
        else:
            parts[-1].append(token)
    return [part for part in parts if part]


class CheckoutSplit(NamedTuple):
    """A leading `git clone` (and its `cd`) separated from the rest of a command."""

    directory: str
    remainder: str


def strip_checkout_prefix(command: str) -> CheckoutSplit | None:
    """Detect `git clone <url> [&& cd <dir>] [&& more]` at the start of a command.

    firstrun has already checked out the repository, so cloning it again would
    be wasted time and would ignore any local changes being tested. The caller
    skips the clone and runs only `remainder`, which is empty if nothing follows.
    """
    match = _CLONE_PREFIX.match(command)
    if not match:
        return None

    try:
        directory = _clone_directory(shlex.split(match["args"]))
    except ValueError:
        return None
    if directory is None:
        return None

    changed_into = match["cd"]
    if changed_into and changed_into.rstrip("/") != directory:
        return None  # the README cd's somewhere else; let the shell sort it out
    return CheckoutSplit(directory, (match["rest"] or "").strip())


def _clone_directory(arguments: list[str]) -> str | None:
    """The directory name `git clone` would create for these arguments."""
    positionals: list[str] = []
    skip_value = False
    for argument in arguments:
        if skip_value:
            skip_value = False
        elif argument.startswith("-"):
            skip_value = argument in _CLONE_OPTIONS_WITH_VALUE
        else:
            positionals.append(argument)

    if not positionals:
        return None
    if len(positionals) > 1:
        return positionals[1].rstrip("/")
    last_part = re.split(r"[/:]", positionals[0].rstrip("/"))[-1]
    return last_part.removesuffix(".git") or None


class Session:
    """The accumulated shell state for one firstrun check."""

    def __init__(self, repo: Path, base_env: Mapping[str, str] | None = None) -> None:
        self.repo = repo.resolve()
        self.cwd = self.repo
        self.env: dict[str, str] = dict(base_env or {})
        self.virtualenv: Path | None = None
        self._checkout_names: set[str] = set()

    @property
    def depth(self) -> int:
        """How many directories below the repository root the session is."""
        return len(self.cwd.relative_to(self.repo).parts)

    @property
    def isolated(self) -> bool:
        """True once a virtualenv is active, which makes `pip install` safe."""
        return self.virtualenv is not None

    def remember_checkout(self, directory: str) -> None:
        """Note that the README cloned into `directory`, so `cd directory` is a no-op."""
        self._checkout_names.add(directory)

    def apply(self, command: str) -> str | None:
        """Handle `command` itself if it only changes shell state.

        Returns a short description of what changed, or None if the command is
        something that must be run in a real shell. Anything unusual (variables,
        command substitution, a missing directory) deliberately returns None so
        the real shell can produce its real error message.
        """
        try:
            words = shlex.split(command)
        except ValueError:
            return None
        if not words or any(word in {"&&", "||", ";", "|", "&"} for word in words):
            return None

        head = words[0]
        if head == "cd" and len(words) == 2:
            return self._change_directory(words[1])
        if head == "export":
            return self._set_variables(words[1:])
        # `PORT=3000` alone sets a variable, but `PORT=3000 npm start` is a
        # command that merely carries one. That must still run, so only treat
        # the line as an assignment when every word on it is one.
        if all(_ENV_ASSIGNMENT.match(word) for word in words):
            return self._set_variables(words)
        if head in ("source", ".") and len(words) == 2:
            return self._activate(words[1])
        if head == "deactivate" and len(words) == 1:
            self.virtualenv = None
            return "deactivated the virtual environment"
        return None

    def record_success(self, command: str) -> None:
        """Carry over state changes made inside a command that just ran successfully.

        `apply` only understands a command that is nothing but a state change.
        READMEs routinely chain them with real work, for example
        `python -m venv .venv && source .venv/bin/activate` or
        `cd backend && npm install`. Those run in a shell that exits afterwards,
        taking the activation or directory change with it. Here we replay just
        the state-changing parts, once the command is known to have worked, so
        the next step sees the world a reader's terminal would be in.

        Replaying afterwards also means the directory or virtualenv exists by now,
        which `apply` needs to check. A failed step is never replayed: its
        state changes cannot be trusted.
        """
        parts = _sequential_commands(command)
        if parts is None or len(parts) < 2:
            return  # a lone command was already offered to `apply`
        for argv in parts:
            self.apply(shlex.join(argv))

    def environment(self, base: Mapping[str, str]) -> dict[str, str]:
        """Layer session variables and any active virtualenv over `base`."""
        merged = {**base, **self.env}
        if self.virtualenv is not None:
            bin_dir = self.virtualenv / "bin"
            merged["VIRTUAL_ENV"] = str(self.virtualenv)
            merged["PATH"] = f"{bin_dir}{os.pathsep}{merged.get('PATH', '')}"
        return merged

    # -- individual state changes ------------------------------------------

    def _change_directory(self, target: str) -> str | None:
        destination = (self.cwd / target).resolve()
        if destination.is_dir() and destination.is_relative_to(self.repo):
            self.cwd = destination
            return f"changed directory to {self._display(destination)}"
        if target.rstrip("/") in self._checkout_names:
            return "already inside the checkout"
        return None

    def _set_variables(self, assignments: list[str]) -> str | None:
        parsed: dict[str, str] = {}
        for assignment in assignments:
            match = _ENV_ASSIGNMENT.match(assignment)
            if match is None:
                continue  # `export NAME` with no value changes nothing we track
            name, value = match.groups()
            if any(char in value for char in _DYNAMIC_VALUE_CHARS):
                return None  # the value depends on the shell; run it for real
            parsed[name] = value
        if not parsed:
            return None
        self.env.update(parsed)
        return f"set {', '.join(sorted(parsed))}"

    def _activate(self, script: str) -> str | None:
        path = (self.cwd / script).resolve()
        if path.name != "activate" or not path.is_file() or not path.is_relative_to(self.repo):
            return None
        self.virtualenv = path.parent.parent
        return f"activated the virtual environment in {self._display(self.virtualenv)}"

    def _display(self, path: Path) -> str:
        relative = path.relative_to(self.repo)
        return str(relative) if relative.parts else "."
