"""Create the throwaway directory that README commands run in."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from .errors import FirstrunError

REMOTE_PREFIXES = ("https://", "http://", "ssh://", "git@", "file://")
CLONE_TIMEOUT_SECONDS = 300

# Directories that are never worth copying, wherever they appear.
ALWAYS_IGNORED = frozenset({".git", "node_modules", "__pycache__", ".venv", "venv"})

# Build output directories. These are only skipped at the top level: a nested
# `src/build/` package is real source code and must survive the copy.
TOP_LEVEL_IGNORED = frozenset({"dist", "build", "target"})


@dataclass(frozen=True, slots=True)
class Workspace:
    """Layout of one firstrun session on disk.

    `home` lives next to the repository rather than inside it, so tools that
    write caches or dotfiles there cannot pollute (or be confused by) the
    project tree.
    """

    root: Path
    repo: Path
    home: Path

    def cleanup(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)


def is_remote(target: str) -> bool:
    """True when `target` looks like a git URL rather than a local path."""
    return target.startswith(REMOTE_PREFIXES)


def create_workspace(target: str) -> Workspace:
    """Clone (remote) or copy (local) `target` into a fresh temporary directory.

    The original local directory is never modified. If anything goes wrong the
    temporary directory is removed before the error propagates.
    """
    root = Path(tempfile.mkdtemp(prefix="firstrun-"))
    repo = root / "repo"
    home = root / "home"
    try:
        home.mkdir()
        if is_remote(target):
            _clone(target, repo)
        else:
            _copy_local(target, repo)
    except BaseException:
        shutil.rmtree(root, ignore_errors=True)
        raise
    return Workspace(root=root, repo=repo, home=home)


def _clone(url: str, destination: Path) -> None:
    # GIT_TERMINAL_PROMPT=0 makes git fail fast on private repositories instead
    # of waiting forever for a username that nobody can type.
    environment = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    command = ["git", "clone", "--depth", "1", "--", url, str(destination)]
    try:
        completed = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=CLONE_TIMEOUT_SECONDS,
            env=environment,
            check=False,
        )
    except FileNotFoundError:
        raise FirstrunError(
            "git is required to clone remote repositories but was not found."
        ) from None
    except subprocess.TimeoutExpired:
        raise FirstrunError(
            f"Cloning {url} took longer than {CLONE_TIMEOUT_SECONDS} seconds."
        ) from None
    if completed.returncode != 0:
        raise FirstrunError(f"Could not clone {url}: {completed.stderr.strip()}")


def _copy_local(target: str, destination: Path) -> None:
    source = Path(target).expanduser().resolve()
    if not source.is_dir():
        raise FirstrunError(f"Target directory does not exist: {target}")
    # symlinks=True keeps links as links. Following them could copy files from
    # outside the repository (or loop forever) into the workspace.
    shutil.copytree(source, destination, symlinks=True, ignore=_ignore_rules(source))


def _ignore_rules(source_root: Path) -> Callable[[str, list[str]], set[str]]:
    def ignore(directory: str, names: list[str]) -> set[str]:
        ignored = {name for name in names if name in ALWAYS_IGNORED}
        if Path(directory) == source_root:
            ignored |= {name for name in names if name in TOP_LEVEL_IGNORED}
        return ignored

    return ignore
