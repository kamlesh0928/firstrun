"""Find out which packages a project says it depends on.

The diagnosis rules use this to tell two very different failures apart:

* "The README never mentions this tool." The fix belongs in the README.
* "The project installs this tool itself, but it was not on the path." The
  README may be perfectly fine; the install did not reach the failing step.

Only the manifest files at the repository root are read, and a file that is
missing or malformed is skipped. This is a hint for friendlier advice, never a
reason to stop a run.
"""

from __future__ import annotations

import json
import re
import tomllib
from collections.abc import Iterator
from pathlib import Path
from typing import Any

# A few executables are installed by a package with a different name.
_PACKAGE_FOR_EXECUTABLE = {
    "py.test": "pytest",
    "sphinx-build": "sphinx",
    "tsc": "typescript",
    "tsserver": "typescript",
}

_REQUIREMENT_NAME = re.compile(r"\s*([A-Za-z0-9][A-Za-z0-9._-]*)")


def declaring_manifest(repo: Path, executable: str) -> str | None:
    """The manifest that lists the package behind `executable`, or None.

    Example: for `pytest` in a project whose `pyproject.toml` has a `dev` extra
    containing it, this returns `"pyproject.toml"`.
    """
    package = normalise(_PACKAGE_FOR_EXECUTABLE.get(executable, executable))
    for manifest, names in _declared_packages(repo):
        if package in names:
            return manifest
    return None


def normalise(name: str) -> str:
    """Compare package names the way pip does: case and `-_.` do not matter."""
    return re.sub(r"[-_.]+", "-", name).lower()


# --------------------------------------------------------------------------
# Readers, one per manifest format
# --------------------------------------------------------------------------


def _declared_packages(repo: Path) -> Iterator[tuple[str, set[str]]]:
    """Yield (manifest file name, normalised package names) for each manifest found."""
    yield "pyproject.toml", _pyproject_packages(repo / "pyproject.toml")
    for requirements in sorted(repo.glob("requirements*.txt")):
        yield requirements.name, _requirements_packages(requirements)
    yield "package.json", _package_json_packages(repo / "package.json")


def _pyproject_packages(path: Path) -> set[str]:
    data = _load_toml(path)
    project = data.get("project", {})
    poetry = data.get("tool", {}).get("poetry", {})

    # PEP 621 and PEP 735 store requirement strings; Poetry stores `name = spec` tables.
    requirement_lists: list[Any] = [project.get("dependencies", [])]
    requirement_lists += list(project.get("optional-dependencies", {}).values())
    requirement_lists += list(data.get("dependency-groups", {}).values())
    requirement_lists.append(data.get("tool", {}).get("uv", {}).get("dev-dependencies", []))

    poetry_tables: list[Any] = [poetry.get("dependencies", {}), poetry.get("dev-dependencies", {})]
    poetry_tables += [group.get("dependencies", {}) for group in poetry.get("group", {}).values()]

    names: set[str] = set()
    for requirements in requirement_lists:
        if isinstance(requirements, list):
            names.update(_requirement_names(requirements))
    for table in poetry_tables:
        if isinstance(table, dict):
            names.update(normalise(name) for name in table)
    return names


def _requirements_packages(path: Path) -> set[str]:
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return set()
    return set(_requirement_names(lines))


def _package_json_packages(path: Path) -> set[str]:
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set()
    if not isinstance(manifest, dict):
        return set()

    names: set[str] = set()
    for section in ("dependencies", "devDependencies", "optionalDependencies"):
        table = manifest.get(section, {})
        if isinstance(table, dict):
            names.update(normalise(name) for name in table)
    return names


# --------------------------------------------------------------------------
# Small helpers
# --------------------------------------------------------------------------


def _load_toml(path: Path) -> dict[str, Any]:
    try:
        return tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        return {}


def _requirement_names(requirements: list[Any]) -> Iterator[str]:
    """Package names from requirement strings such as `pytest>=8; python_version>'3.9'`.

    Anything that is not a plain requirement (comments, `-r other.txt`,
    `{include-group = "dev"}` tables) is ignored.
    """
    for requirement in requirements:
        if not isinstance(requirement, str):
            continue
        match = _REQUIREMENT_NAME.match(requirement)
        if match:
            yield normalise(match.group(1))
