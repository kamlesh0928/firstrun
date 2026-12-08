"""Find out which language runtime a project wants and which one is installed."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import tomllib
from dataclasses import dataclass
from pathlib import Path

Version = tuple[int, ...]

_VERSION_NUMBER = re.compile(r"\d+(?:\.\d+)*")
_PROBE_TIMEOUT_SECONDS = 5

# How many leading version components must agree for a *pinned* version.
# Node majors are what matter; Python and Go break on minor releases.
_PINNED_PRECISION = {"node": 1, "python": 2, "go": 2}

_DISPLAY_NAMES = {"node": "Node", "python": "Python", "go": "Go"}


@dataclass(frozen=True, slots=True)
class Requirement:
    """A runtime version the project asks for."""

    runtime: str
    version: Version
    pinned: bool  # True for `.nvmrc`-style exact pins, False for `>=` style minimums
    source: str  # the file that states it

    @property
    def display_name(self) -> str:
        return _DISPLAY_NAMES.get(self.runtime, self.runtime)

    def describe(self) -> str:
        number = ".".join(str(part) for part in self.version)
        return f"{self.display_name} {number}" if self.pinned else f"{self.display_name} {number}+"

    def is_met_by(self, installed: Version) -> bool:
        if not self.pinned:
            return _pad(installed, len(self.version)) >= self.version
        precision = min(_PINNED_PRECISION.get(self.runtime, 1), len(self.version))
        return _pad(installed, precision)[:precision] == self.version[:precision]


def _pad(version: Version, length: int) -> Version:
    return version + (0,) * max(0, length - len(version))


def parse_version(text: str) -> Version | None:
    """The first dotted number in `text`, e.g. "v20.11.0" -> (20, 11, 0)."""
    match = _VERSION_NUMBER.search(text)
    return tuple(int(part) for part in match.group().split(".")) if match else None


def _lowest_version(spec: str) -> Version | None:
    """The smallest version mentioned in a range like ">=3.9,<3.13" or "^18 || >=20"."""
    found = [tuple(int(p) for p in m.split(".")) for m in _VERSION_NUMBER.findall(spec)]
    return min(found) if found else None


def required_version(repo: Path, runtime: str) -> Requirement | None:
    """The version of `runtime` the project asks for, if it says so anywhere."""
    finders = {"node": _node_requirement, "python": _python_requirement, "go": _go_requirement}
    finder = finders.get(runtime)
    return finder(repo) if finder else None


def detect_runtime(repo: Path) -> str | None:
    """Guess the project's main runtime from the files at its root."""
    markers = (
        ("node", ("package.json",)),
        ("python", ("pyproject.toml", "requirements.txt", "setup.py", "Pipfile")),
        ("go", ("go.mod",)),
        ("rust", ("Cargo.toml",)),
    )
    for runtime, names in markers:
        if any((repo / name).exists() for name in names):
            return runtime
    return None


def _read(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def _node_requirement(repo: Path) -> Requirement | None:
    for name in (".nvmrc", ".node-version"):
        text = _read(repo / name)
        # `lts/*` and `node` name no number, so they simply do not match.
        if text and (match := re.match(r"\s*v?(\d+(?:\.\d+)*)", text)):
            return Requirement("node", parse_version(match.group(1)) or (), True, name)

    manifest = _read(repo / "package.json")
    if manifest:
        try:
            engines = json.loads(manifest).get("engines", {})
        except (ValueError, AttributeError):
            return None
        spec = engines.get("node") if isinstance(engines, dict) else None
        version = _lowest_version(spec) if isinstance(spec, str) else None
        if version:
            return Requirement("node", version, False, "package.json (engines.node)")
    return None


def _python_requirement(repo: Path) -> Requirement | None:
    text = _read(repo / ".python-version")
    if text and (version := parse_version(text.splitlines()[0] if text.strip() else "")):
        return Requirement("python", version, True, ".python-version")

    raw = _read(repo / "pyproject.toml")
    if raw:
        try:
            data = tomllib.loads(raw)
        except tomllib.TOMLDecodeError:
            return None
        spec = data.get("project", {}).get("requires-python")
        source = "pyproject.toml (requires-python)"
        if not spec:
            spec = data.get("tool", {}).get("poetry", {}).get("dependencies", {}).get("python")
            source = "pyproject.toml (tool.poetry.dependencies.python)"
        version = _lowest_version(spec) if isinstance(spec, str) else None
        if version:
            return Requirement("python", version, False, source)
    return None


def _go_requirement(repo: Path) -> Requirement | None:
    text = _read(repo / "go.mod")
    match = re.search(r"^go\s+(\d+(?:\.\d+)*)", text or "", re.MULTILINE)
    if match and (version := parse_version(match.group(1))):
        return Requirement("go", version, False, "go.mod")
    return None


def installed_version(runtime: str) -> Version | None:
    """Ask the machine which version of `runtime` is on PATH, or None if absent."""
    commands = {
        "node": [["node", "--version"]],
        "python": [["python", "--version"], ["python3", "--version"]],
        "go": [["go", "version"]],
    }
    for command in commands.get(runtime, []):
        if shutil.which(command[0]) is None:
            continue
        try:
            completed = subprocess.run(
                command,
                capture_output=True,
                text=True,
                timeout=_PROBE_TIMEOUT_SECONDS,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            continue
        version = parse_version(completed.stdout + completed.stderr)
        if version:
            return version
    return None
