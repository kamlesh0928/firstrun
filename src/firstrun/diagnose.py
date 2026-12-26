"""Explain *why* a README step failed, and what to change in the README.

Everything here is deterministic pattern matching over the failing command's
output and the repository's files. No network access, no language model.

Each rule is a small function that takes a `DiagnosisContext` and returns a
`Diagnosis` or None. To add a rule, write the function and append it to `RULES`.
"""

from __future__ import annotations

import difflib
import json
import os
import re
import tomllib
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from .classifier import simple_commands
from .dependencies import declaring_manifest, project_commands
from .models import Diagnosis, Step
from .parser import prerequisites_text
from .runtimes import Version, installed_version, required_version

# Directories that are never interesting when searching the repo for a file.
_SKIPPED_DIRECTORIES = frozenset({".git", "node_modules", ".venv", "venv", "__pycache__"})
_MAX_PATHS_SCANNED = 20_000

_ENV_TEMPLATES = (".env.example", ".env.sample", ".env.template")


@dataclass(frozen=True, slots=True)
class DiagnosisContext:
    """Everything a rule may look at."""

    step: Step
    output: str  # combined stdout and stderr of the failed step
    repo: Path
    cwd: Path  # where the step actually ran
    readme: str
    all_steps: Sequence[Step]  # every command in the README, in order
    step_index: int  # position of `step` within `all_steps`
    probe_version: Callable[[str], Version | None] = field(default=installed_version)
    docker: bool = False  # steps ran in throwaway containers (--docker)

    def find_file(self, *names: str) -> Path | None:
        """The first of `names` that exists in the working directory or repo root."""
        for directory in (self.cwd, self.repo):
            for name in names:
                candidate = directory / name
                if candidate.is_file():
                    return candidate
        return None

    def tools_used(self) -> set[str]:
        """Names of the programs the failing step invokes."""
        return {argv[0] for argv in simple_commands(self.step.command)}


Rule = Callable[[DiagnosisContext], Diagnosis | None]


# --------------------------------------------------------------------------
# Rule: a program is not installed
# --------------------------------------------------------------------------

_MISSING_COMMAND_PATTERNS = (
    re.compile(r"([\w.+-]+): command not found"),
    re.compile(r": ([\w.+-]+): not found"),  # dash: "sh: 1: vite: not found"
    re.compile(r"'([\w.+-]+)' is not recognized as an internal or external command"),
    re.compile(r"spawn ([\w.+-]+) ENOENT"),
    re.compile(r'exec: "([\w.+-]+)": executable file not found'),
)

# Compilers are covered by `missing_system_dependency`, which knows the package name.
_BUILD_TOOLS = frozenset({"gcc", "g++", "cc", "c++", "make", "cmake", "pg_config"})

# Which words in a Prerequisites section count as "the README mentions this tool".
_PREREQUISITE_ALIASES = {
    "npm": ("npm", "node"),
    "npx": ("npx", "npm", "node"),
    "pip": ("pip", "python"),
    "pip3": ("pip", "python"),
    "python3": ("python3", "python"),
    "node": ("node", "nodejs"),
}


def _missing_tool(context: DiagnosisContext) -> str | None:
    """The program the shell could not find, ignoring compilers (see `_BUILD_TOOLS`)."""
    tool = _first_match(_MISSING_COMMAND_PATTERNS, context.output)
    return None if tool in _BUILD_TOOLS else tool


def command_not_found(context: DiagnosisContext) -> Diagnosis | None:
    """A program the step needs is not installed, and the README may not say so."""
    tool = _missing_tool(context)
    if tool is None:
        return None
    if declaring_manifest(context.repo, tool):
        # The project installs this tool itself, so "add it to Prerequisites" would
        # be wrong advice. `installed_dependency_not_found` explains it properly.
        return None

    own_command = project_commands(context.repo).get(tool)
    if own_command:
        return _own_command_missing(context, tool, own_command)

    prerequisites = prerequisites_text(context.readme)
    aliases = _PREREQUISITE_ALIASES.get(tool, (tool,))
    documented = any(
        re.search(rf"\b{re.escape(alias)}\b", prerequisites, re.IGNORECASE) for alias in aliases
    )

    if documented:
        return Diagnosis(
            f"`{tool}` is not installed",
            f"The README lists `{tool}` as a prerequisite, but it is missing on this machine.",
        )
    return Diagnosis(
        f"`{tool}` is used but not listed as a prerequisite",
        f"This step needs `{tool}`, which is not installed here "
        "and which the README never mentions.",
        f"Add `{tool}` (with a minimum version and an install link) to the Prerequisites section.",
    )


def _own_command_missing(context: DiagnosisContext, tool: str, install: str) -> Diagnosis:
    """The command is one the project itself provides, so it exists only after an install."""
    earlier = context.all_steps[: context.step_index]
    if any(
        _installs_project_dependencies(step.command) or "pip install" in step.command
        for step in earlier
    ):
        return Diagnosis(
            f"`{tool}` is provided by this project, but it was not found",
            f"`{tool}` comes from installing the project itself. An earlier step installs "
            "something, but not in a way this step can see (a virtual environment that is not "
            "active, or an install that failed).",
        )
    return Diagnosis(
        f"`{tool}` only exists after the project is installed",
        f"This step runs `{tool}`, a command the project provides, but no step before it "
        "installs the project.",
        f"Add an install step such as `{install}` before this one.",
    )


# --------------------------------------------------------------------------
# Rule: a required environment variable is not set
# --------------------------------------------------------------------------

_ENV_NAME = r"([A-Z][A-Z0-9_]{2,})"
_MISSING_ENV_PATTERNS = (
    re.compile(rf"{_ENV_NAME} (?:is|are) (?:not set|not defined|undefined|missing|required)"),
    re.compile(rf"[Mm]issing required environment variable[: ]+{_ENV_NAME}"),
    re.compile(rf"environment variable {_ENV_NAME} (?:is )?(?:not set|required|missing|undefined)"),
    re.compile(rf"process\.env\.{_ENV_NAME} is (?:undefined|not set)"),
)
_KEY_ERROR = re.compile(rf"KeyError: ['\"]{_ENV_NAME}['\"]")


def missing_environment(context: DiagnosisContext) -> Diagnosis | None:
    """A required environment variable is unset, and the README may not explain it."""
    name = _first_match(_MISSING_ENV_PATTERNS, context.output)
    if name is None and "environ" in context.output:
        # A bare KeyError is only an env-var problem if the traceback says so.
        name = _first_match((_KEY_ERROR,), context.output)
    if name is None:
        return None

    template = context.find_file(*_ENV_TEMPLATES)
    title = f"Environment variable {name} is not set"

    if template is None:
        return Diagnosis(
            title,
            f"{name} must be set, and the repository has no .env.example to copy from.",
            f"Document {name} (what it is and an example value), or add an .env.example file.",
        )
    if template.name not in context.readme:
        return Diagnosis(
            title,
            f"The repository has {template.name}, but the README never tells readers to use it.",
            f"Add a step before this one: `cp {template.name} .env`, "
            f"and say that {name} needs a value.",
        )
    if name not in template.read_text(encoding="utf-8", errors="replace"):
        return Diagnosis(
            title,
            f"{template.name} does not define {name}.",
            f"Add {name} to {template.name}.",
        )
    return Diagnosis(title, f"{name} is documented in {template.name} but has no value here.")


# --------------------------------------------------------------------------
# Rule: the installed runtime is older than the project asks for
# --------------------------------------------------------------------------

_RUNTIME_OF_TOOL = {
    "node": "node", "npm": "node", "npx": "node", "yarn": "node", "pnpm": "node",
    "python": "python", "python3": "python", "pip": "python", "pip3": "python",
    "pytest": "python", "poetry": "python", "uv": "python",
    "go": "go",
}  # fmt: skip


def runtime_version_mismatch(context: DiagnosisContext) -> Diagnosis | None:
    """The installed Node, Python or Go is older than the project asks for."""
    runtimes = {_RUNTIME_OF_TOOL[tool] for tool in context.tools_used() if tool in _RUNTIME_OF_TOOL}
    for runtime in sorted(runtimes):
        requirement = required_version(context.repo, runtime)
        installed = context.probe_version(runtime)
        if requirement is None or installed is None or requirement.is_met_by(installed):
            continue

        found = f"{requirement.display_name} {'.'.join(str(part) for part in installed)}"
        major = requirement.version[0]
        already_documented = re.search(
            rf"{requirement.display_name}(?:\.js)?\D{{0,12}}{major}", context.readme, re.IGNORECASE
        )
        return Diagnosis(
            "Runtime version mismatch",
            f"Requires {requirement.describe()} (from {requirement.source}), found {found}.",
            None
            if already_documented
            else f"State the required {requirement.describe()} in the Prerequisites section.",
        )
    return None


# --------------------------------------------------------------------------
# Rule: --docker runs every step in a fresh container
# --------------------------------------------------------------------------

_TOOLCHAIN_SETUP = re.compile(r"\brustup\s+(?:target|component|toolchain)\b")
_TOOLCHAIN_MISSING = re.compile(
    r"may not be installed|can't find crate for|component .{0,40} is (?:not )?(?:installed|missing)"
)


def docker_state_not_shared(context: DiagnosisContext) -> Diagnosis | None:
    """An earlier step changed the toolchain, but each --docker step starts from a clean image."""
    if not context.docker or not _TOOLCHAIN_MISSING.search(context.output):
        return None
    if not any(
        _TOOLCHAIN_SETUP.search(step.command) for step in context.all_steps[: context.step_index]
    ):
        return None
    return Diagnosis(
        "Not a README problem: --docker does not keep changes outside the repository",
        "An earlier step added a toolchain component, but with --docker every step runs in a "
        "fresh container, so anything installed outside the repository folder (rustup targets, "
        "system packages, global installs) is gone by the next step. Run this check without "
        "--docker to confirm.",
    )


# --------------------------------------------------------------------------
# Rule: the README runs a script/target that the project does not define
# --------------------------------------------------------------------------

# Package-manager subcommands that are not user scripts (`yarn install`, `pnpm add`, ...).
_PACKAGE_MANAGER_BUILTINS = frozenset(
    {
        "install", "i", "ci", "add", "remove", "rm", "update", "upgrade", "init", "publish",
        "exec", "dlx", "link", "unlink", "audit", "outdated", "cache", "config", "create",
        "global", "info", "list", "ls", "pack", "why", "workspaces", "workspace", "set", "get",
        "version", "versions", "login", "logout", "whoami", "help", "dedupe", "prune", "rebuild",
    }
)  # fmt: skip

# `npm start` is shorthand for `npm run start`. (These only reach the rule after a
# failure, so npm's default of running server.js when no start script exists is moot.)
_NPM_SCRIPT_SHORTHANDS = frozenset({"start", "test", "stop", "restart"})

_SCRIPT_KIND_LABELS = {
    "scripts": "package.json script",
    "make": "Makefile target",
    "just": "justfile recipe",
    "poe": "Poe task",
}


def undefined_script(context: DiagnosisContext) -> Diagnosis | None:
    """The README runs a script or make target that the project does not define."""
    for argv in simple_commands(context.step.command):
        reference = _script_reference(argv)
        if reference is None:
            continue
        kind, name = reference
        defined = _defined_names(context, kind)
        if defined is None or name in defined:
            continue

        label = _SCRIPT_KIND_LABELS[kind]
        close = difflib.get_close_matches(name, sorted(defined), n=1)
        hint = f" Did you mean `{close[0]}`?" if close else ""
        available = f" Available: {', '.join(sorted(defined)[:8])}." if defined else ""
        return Diagnosis(
            f"Undefined {label}: {name}",
            f"The README runs `{' '.join(argv)}`, but the project defines no {label} "
            f"called `{name}`.{available}{hint}",
            f"Correct the command in the README to use an existing {label}, or define `{name}`.",
        )
    return None


def _script_reference(argv: list[str]) -> tuple[str, str] | None:
    """Which (kind of script, name) does this command ask for?"""
    tool, rest = argv[0], [word for word in argv[1:] if not word.startswith("-")]
    if not rest:
        return None
    if tool in ("npm", "pnpm", "yarn") and rest[0] in ("run", "run-script") and len(rest) > 1:
        return "scripts", rest[1]
    if tool == "npm" and rest[0] in _NPM_SCRIPT_SHORTHANDS:
        return "scripts", rest[0]
    if tool in ("pnpm", "yarn") and rest[0] not in _PACKAGE_MANAGER_BUILTINS:
        return "scripts", rest[0]
    if tool == "make":
        return "make", rest[0]
    if tool == "just":
        return "just", rest[0]
    if tool == "poe":
        return "poe", rest[0]
    return None


def _defined_names(context: DiagnosisContext, kind: str) -> set[str] | None:
    """Names the project defines for `kind`, or None if the defining file is absent."""
    if kind == "scripts":
        return _package_json_scripts(context)
    if kind == "make":
        return _makefile_targets(context)
    if kind == "just":
        return _justfile_recipes(context)
    return _poe_tasks(context)


def _package_json_scripts(context: DiagnosisContext) -> set[str] | None:
    manifest = context.find_file("package.json")
    if manifest is None:
        return None
    try:
        scripts = json.loads(manifest.read_text(encoding="utf-8")).get("scripts", {})
    except (OSError, ValueError, AttributeError):
        return None
    return set(scripts) if isinstance(scripts, dict) else set()


def _makefile_targets(context: DiagnosisContext) -> set[str] | None:
    makefile = context.find_file("Makefile", "makefile", "GNUmakefile")
    if makefile is None:
        return None
    text = makefile.read_text(encoding="utf-8", errors="replace")
    targets: set[str] = set()
    # `name:` at the start of a line, but not a `name := value` assignment.
    for line_targets in re.findall(r"^([A-Za-z0-9_.\- ]+?)\s*:(?![=:])", text, re.MULTILINE):
        targets.update(line_targets.split())
    for phony in re.findall(r"^\.PHONY\s*:\s*(.+)$", text, re.MULTILINE):
        targets.update(phony.split())
    targets.discard(".PHONY")
    return targets


def _justfile_recipes(context: DiagnosisContext) -> set[str] | None:
    justfile = context.find_file("justfile", "Justfile")
    if justfile is None:
        return None
    text = justfile.read_text(encoding="utf-8", errors="replace")
    return set(re.findall(r"^@?([A-Za-z_][\w-]*)\b[^\n:=]*:(?!=)", text, re.MULTILINE))


def _poe_tasks(context: DiagnosisContext) -> set[str] | None:
    pyproject = context.find_file("pyproject.toml")
    if pyproject is None:
        return None
    try:
        data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        return None
    return set(data.get("tool", {}).get("poe", {}).get("tasks", {}))


# --------------------------------------------------------------------------
# Rule: the port the app wants is already taken
# --------------------------------------------------------------------------

_PORT_IN_USE = re.compile(
    r"EADDRINUSE|address already in use|port \d+ is (?:already )?in use", re.IGNORECASE
)
_PORT_NUMBER = re.compile(r"(?::|port )(\d{2,5})\b")


def port_in_use(context: DiagnosisContext) -> Diagnosis | None:
    """A server could not start because its port is already taken."""
    if not _PORT_IN_USE.search(context.output):
        return None
    port = _PORT_NUMBER.search(context.output)
    which = f"Port {port.group(1)}" if port else "The port"
    return Diagnosis(
        "Port already in use",
        f"{which} is already taken by another process on this machine.",
        "Say which port the app uses and how to change it (for example `PORT=3001 npm start`).",
    )


# --------------------------------------------------------------------------
# Rule: a system library or compiler is missing
# --------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _SystemDependency:
    pattern: re.Pattern[str]
    needs: str
    apt: str  # Debian/Ubuntu package(s)
    mac: str  # a full command for macOS


_SYSTEM_DEPENDENCIES = (
    _SystemDependency(
        re.compile(r"pg_config|libpq-fe\.h|libpq\.", re.IGNORECASE),
        "the PostgreSQL client library",
        "libpq-dev",
        "brew install libpq",
    ),
    _SystemDependency(
        re.compile(
            r"\b(?:gcc|g\+\+|cc|make|cmake): (?:command )?not found"
            r"|unable to execute '?(?:gcc|cc)"
            r"|error: command '[\w-]*(?:gcc|cc)' failed"
            r"|Microsoft Visual C\+\+ [\d.]+ or greater is required",
            re.IGNORECASE,
        ),
        "a C/C++ compiler and build tools",
        "build-essential",
        "xcode-select --install",
    ),
    _SystemDependency(
        re.compile(r"Python\.h: No such file"),
        "the Python development headers",
        "python3-dev",
        "brew install python",
    ),
    _SystemDependency(
        re.compile(r"openssl/(?:ssl|crypto|evp)\.h|Could not find openssl", re.IGNORECASE),
        "the OpenSSL development headers",
        "libssl-dev",
        "brew install openssl",
    ),
    _SystemDependency(
        re.compile(r"\bffi\.h\b"),
        "the libffi development headers",
        "libffi-dev",
        "brew install libffi",
    ),
    _SystemDependency(
        re.compile(r"gyp ERR!"),
        "the build tools node-gyp relies on",
        "build-essential python3",
        "xcode-select --install",
    ),
)


def missing_system_dependency(context: DiagnosisContext) -> Diagnosis | None:
    """A compiler or system library that the build needs is not installed."""
    for dependency in _SYSTEM_DEPENDENCIES:
        if dependency.pattern.search(context.output):
            return Diagnosis(
                "Missing system dependency",
                f"The build needs {dependency.needs}, which is not installed on this machine.",
                "List the system packages in Prerequisites. "
                f"Debian/Ubuntu: `sudo apt install {dependency.apt}`. macOS: `{dependency.mac}`.",
            )
    return None


# --------------------------------------------------------------------------
# Rule: the step ran in the wrong directory
# --------------------------------------------------------------------------

_MISSING_FILE_PATTERNS = (
    re.compile(
        r"(?:bash|sh|zsh|dash)(?:: line \d+)?: (?:\d+: )?(?:cd: )?"
        r"([^:\n]+): No such file or directory"
    ),
    re.compile(
        r"^[\w.+-]+: (?:cannot (?:open|access|stat) )?'?([^':\n]+)'?: No such file or directory",
        re.MULTILINE,
    ),
    re.compile(r"can't open file '([^']+)'"),
    re.compile(r"ENOENT: no such file or directory, \w+ '([^']+)'"),
    re.compile(r"cannot open ([^\s:]+)"),  # dash: "sh: 0: cannot open scripts/setup.sh"
)


def wrong_working_directory(context: DiagnosisContext) -> Diagnosis | None:
    """A file exists in the repository, just not where this step looked for it."""
    missing = _first_match(_MISSING_FILE_PATTERNS, context.output)
    if missing is None:
        return None

    relative = _relative_to_repo(missing.strip(), context)
    if not relative or relative.startswith(".env"):
        return None  # a missing .env is the environment rule's business

    matches = sorted(_directories_containing(context.repo, relative), key=len)
    if not matches or (len(matches) > 1 and len(matches[0]) == len(matches[1])):
        return None  # nothing found, or no single obvious candidate

    prefix = matches[0]
    if prefix == "":
        return None  # it exists at the repo root, so the directory is not the problem
    return Diagnosis(
        "Step is probably run from the wrong directory",
        f"`{relative}` was not found here, but it exists under `{prefix}/`.",
        f"Add `cd {prefix}` before this step.",
    )


def _relative_to_repo(path_text: str, context: DiagnosisContext) -> str:
    path = Path(path_text)
    if path.is_absolute():
        try:
            return path.relative_to(context.cwd).as_posix()
        except ValueError:
            return path.name
    return path.as_posix().removeprefix("./")


def _directories_containing(repo: Path, relative: str) -> Iterator[str]:
    """Directories (relative to `repo`) under which `relative` exists as a file or folder."""
    suffix = "/" + relative
    for candidate in _walk_relative_paths(repo):
        if candidate == relative:
            yield ""
        elif candidate.endswith(suffix):
            yield candidate[: -len(suffix)]


def _walk_relative_paths(repo: Path) -> Iterator[str]:
    scanned = 0
    for directory, subdirectories, files in os.walk(repo):
        subdirectories[:] = [name for name in subdirectories if name not in _SKIPPED_DIRECTORIES]
        base = Path(directory).relative_to(repo)
        for name in (*subdirectories, *files):
            scanned += 1
            if scanned > _MAX_PATHS_SCANNED:
                return
            yield (base / name).as_posix()


# --------------------------------------------------------------------------
# Rule: HTTPS certificate verification failed
# --------------------------------------------------------------------------

_TLS_FAILURE = re.compile(
    r"SELF_SIGNED_CERT_IN_CHAIN|UNABLE_TO_GET_ISSUER_CERT|CERTIFICATE_VERIFY_FAILED"
    r"|unable to get local issuer certificate|x509: certificate signed by unknown authority",
    re.IGNORECASE,
)


def tls_certificate_error(context: DiagnosisContext) -> Diagnosis | None:
    """A download failed certificate checks, which points at the network, not the README."""
    if not _TLS_FAILURE.search(context.output):
        return None
    # No README fix: the README is fine, this machine's network is the problem.
    return Diagnosis(
        "HTTPS certificate verification failed",
        "A download was blocked by an untrusted certificate. This usually means a corporate "
        "or sandbox proxy re-signs HTTPS traffic, so the problem is this machine's network, "
        "not the README. firstrun passes CA-bundle variables such as NODE_EXTRA_CA_CERTS and "
        "REQUESTS_CA_BUNDLE through; make sure they are set, or use --pass-env for others.",
    )


# --------------------------------------------------------------------------
# Rule: dependency resolution failed
# --------------------------------------------------------------------------

_DEPENDENCY_CONFLICT = re.compile(
    r"ERESOLVE|No matching distribution found|ResolutionImpossible"
    r"|dependency resolver does not currently|Could not resolve dependencies",
    re.IGNORECASE,
)


def dependency_conflict(context: DiagnosisContext) -> Diagnosis | None:
    """The package manager could not resolve a compatible set of versions."""
    if not _DEPENDENCY_CONFLICT.search(context.output):
        return None
    return Diagnosis(
        "Dependency conflict",
        "The package manager could not find a set of versions that satisfy the project.",
        "Commit a lockfile that resolves cleanly, and document the supported runtime "
        "version or any flag readers need (for example `--legacy-peer-deps`).",
    )


# --------------------------------------------------------------------------
# Rule: a step needs dependencies that no earlier step installs
# --------------------------------------------------------------------------

_NODE_TOOLS = frozenset({"npm", "npx", "node", "yarn", "pnpm"})
_PYTHON_TOOLS = frozenset(
    {"python", "python3", "pytest", "flask", "uvicorn", "gunicorn", "django-admin"}
)

_NODE_DEPENDENCIES_MISSING = re.compile(
    r"Cannot find module|MODULE_NOT_FOUND|ERR_MODULE_NOT_FOUND"
    r"|sh: \d+: [\w.-]+: not found|[\w.-]+: command not found"
)
_PYTHON_DEPENDENCIES_MISSING = re.compile(r"ModuleNotFoundError|No module named")

_NODE_INSTALL = re.compile(
    r"\b(?:npm|pnpm|bun)\s+(?:install|i|ci)\b|\byarn(?:\s+install)?\s*(?:$|&&|;)"
)
_PYTHON_INSTALL = re.compile(
    r"\bpip3?\s+install\b|\bpoetry\s+install\b|\buv\s+sync\b|\bpipenv\s+install\b|\bpdm\s+install\b"
)


def step_order(context: DiagnosisContext) -> Diagnosis | None:
    """A step needs installed dependencies, but the install is late or missing."""
    tools = context.tools_used()
    if tools & _NODE_TOOLS and _NODE_DEPENDENCIES_MISSING.search(context.output):
        if (context.cwd / "node_modules").exists() or (context.repo / "node_modules").exists():
            return None  # dependencies are present; something else is wrong
        return _order_diagnosis(context, _NODE_INSTALL, "`npm install`")
    if tools & _PYTHON_TOOLS and _PYTHON_DEPENDENCIES_MISSING.search(context.output):
        return _order_diagnosis(context, _PYTHON_INSTALL, "`pip install -r requirements.txt`")
    return None


def _installs_project_dependencies(command: str) -> bool:
    """True for `npm install` or `pip install -r requirements.txt`, not `npm i some-package`.

    A later `npm i --save lodash` tells consumers how to add the library to their
    own project. It does not install this project's dependencies, so moving it
    earlier would be wrong advice.
    """
    return any(_is_project_install(argv) for argv in simple_commands(command))


def _is_project_install(argv: list[str]) -> bool:
    tool, rest = argv[0], argv[1:]
    positional = [word for word in rest[1:] if not word.startswith("-")]
    if tool in ("npm", "pnpm", "bun"):
        return rest[:1] in (["install"], ["i"], ["ci"]) and not positional
    if tool == "yarn":
        return (not rest or rest[0] == "install") and not positional
    if tool in ("pip", "pip3") or (tool in ("python", "python3") and rest[:2] == ["-m", "pip"]):
        project_flags = ("-r", "--requirement", "-e", "--editable")
        return "." in rest or any(flag in rest for flag in project_flags)
    if tool in ("poetry", "pipenv", "pdm"):
        return rest[:1] == ["install"]
    return tool == "uv" and rest[:1] == ["sync"]


def _order_diagnosis(
    context: DiagnosisContext, install_pattern: re.Pattern[str], example: str
) -> Diagnosis | None:
    if install_pattern.search(context.step.command):
        return None  # the step is itself the install

    before = context.all_steps[: context.step_index]
    after = context.all_steps[context.step_index + 1 :]
    if any(install_pattern.search(step.command) for step in before):
        return None  # an install ran first; it failed or was skipped, which is reported already

    if any(
        install_pattern.search(step.command) and _installs_project_dependencies(step.command)
        for step in after
    ):
        return Diagnosis(
            "Steps are in the wrong order",
            "This step needs dependencies, but the README installs them only afterwards.",
            "Move the install step before this one.",
        )
    return Diagnosis(
        "Dependencies are never installed",
        "This step needs dependencies, but no step in the README installs them.",
        f"Add an install step such as {example} before this one.",
    )


# --------------------------------------------------------------------------
# Rule: a tool the project installs itself cannot be found
# --------------------------------------------------------------------------


def installed_dependency_not_found(context: DiagnosisContext) -> Diagnosis | None:
    """A tool the project's own manifest lists, such as `pytest`, was not found.

    That is not a missing prerequisite: `pip install` or `npm install` is meant
    to provide it. Either the README never installs it, or the install happened
    somewhere this step cannot see (a virtual environment that is not active,
    for instance). Only tools the step invokes directly are reported here; for a
    tool reached through `npm run`, `step_order` already tells the same story.
    """
    tool = _missing_tool(context)
    if tool is None or tool not in context.tools_used():
        return None
    manifest = declaring_manifest(context.repo, tool)
    if manifest is None:
        return None

    installed_earlier = any(
        _NODE_INSTALL.search(step.command) or _PYTHON_INSTALL.search(step.command)
        for step in context.all_steps[: context.step_index]
    )
    if installed_earlier:
        return Diagnosis(
            f"`{tool}` is a project dependency, but it was not found",
            f"{manifest} lists `{tool}`, and an earlier README step installs dependencies. "
            f"That install most likely did not reach this step, for example because it ran "
            f"outside the virtual environment this step uses, or it skipped the extras "
            f"that provide `{tool}`.",
        )
    return Diagnosis(
        f"`{tool}` is never installed",
        f"{manifest} lists `{tool}`, but no step before this one installs the "
        "project's dependencies.",
        f"Add an install step before this one so that `{tool}` is available.",
    )


# --------------------------------------------------------------------------
# Entry point
# --------------------------------------------------------------------------

RULES: tuple[Rule, ...] = (
    missing_system_dependency,
    command_not_found,
    installed_dependency_not_found,
    docker_state_not_shared,
    missing_environment,
    runtime_version_mismatch,
    undefined_script,
    port_in_use,
    wrong_working_directory,
    tls_certificate_error,
    dependency_conflict,
    step_order,
)


def diagnose(context: DiagnosisContext) -> list[Diagnosis]:
    """Run every rule and return the diagnoses that apply, in rule order."""
    diagnoses: list[Diagnosis] = []
    for rule in RULES:
        try:
            diagnosis = rule(context)
        except Exception:
            # Diagnosis is advisory. A bug in one heuristic must never hide the
            # real failure the user needs to see, so a broken rule is skipped.
            continue
        if diagnosis is not None:
            diagnoses.append(diagnosis)
    return diagnoses


def _first_match(patterns: Sequence[re.Pattern[str]], text: str) -> str | None:
    for pattern in patterns:
        match = pattern.search(text)
        if match:
            return match.group(1)
    return None
