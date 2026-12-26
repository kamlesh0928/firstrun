"""Decide whether a README command is safe to run automatically.

This is a guardrail against accidents, not a security boundary. It stops
firstrun from running `sudo`, global installs, or `curl | sh` by default, but a
repository you do not trust can still hide harm inside its own scripts. Use
`--docker` for those.

How a command is judged:

1. The command is split into simple commands on `&&`, `||`, `;` and `|`, using
   real shell tokenisation, so quoting is respected.
2. Each simple command gets its own verdict.
3. The most restrictive verdict wins: UNSAFE > LONG_RUNNING > SAFE > PREREQUISITE_CHECK.

Point 3 is what keeps `npm start; sudo rm -rf /` from being treated as a
harmless server command.
"""

from __future__ import annotations

import re
import shlex
from pathlib import PurePosixPath
from typing import NamedTuple

from .models import Classification

SAFE = Classification.SAFE
UNSAFE = Classification.UNSAFE
LONG_RUNNING = Classification.LONG_RUNNING
PREREQUISITE_CHECK = Classification.PREREQUISITE_CHECK


class Verdict(NamedTuple):
    """A classification plus the human-readable reason behind it."""

    classification: Classification
    reason: str = ""


class _Segment(NamedTuple):
    argv: list[str]
    piped_from_previous: bool


# --------------------------------------------------------------------------
# Rule tables. Edit these, not the logic below, to teach firstrun new tools.
# --------------------------------------------------------------------------

ALWAYS_UNSAFE: dict[str, str] = {
    "sudo": "needs elevated privileges",
    "su": "needs elevated privileges",
    "doas": "needs elevated privileges",
    "rm": "deletes files",
    "brew": "installs system packages",
    "apt": "installs system packages",
    "apt-get": "installs system packages",
    "yum": "installs system packages",
    "dnf": "installs system packages",
    "pacman": "installs system packages",
    "apk": "installs system packages",
    "snap": "installs system packages",
    "choco": "installs system packages",
    "winget": "installs system packages",
    "pipx": "installs a global command",
    "systemctl": "manages system services",
    "service": "manages system services",
    "launchctl": "manages system services",
    "eval": "runs dynamically built code",
    "chown": "changes file ownership",
    "chgrp": "changes file ownership",
    "mount": "changes the host's file systems",
    "umount": "changes the host's file systems",
    "dd": "can overwrite raw devices",
    "mkfs": "can overwrite raw devices",
    "shutdown": "affects the host machine",
    "reboot": "affects the host machine",
    "kill": "affects processes outside the project",
    "killall": "affects processes outside the project",
    "pkill": "affects processes outside the project",
    "crontab": "changes scheduled jobs",
    "ssh": "connects to a remote host",
    "scp": "connects to a remote host",
    "rsync": "connects to a remote host",
}

# Tools that build, run, or inspect a project. Anything not listed here (and not
# a script inside the repository) is treated as unrecognised, hence UNSAFE.
SAFE_TOOLS = frozenset(
    {
        # JavaScript / TypeScript
        "npm", "npx", "pnpm", "yarn", "bun", "node", "deno", "corepack",
        "tsc", "vite", "next", "nuxt", "ng", "turbo", "nx",
        # Python
        "python", "python3", "pip", "pip3", "poetry", "uv", "pipenv", "pdm", "hatch",
        "pytest", "tox", "nox", "flask", "django-admin", "uvicorn", "gunicorn",
        "alembic", "ruff", "black", "mypy", "pre-commit", "jupyter", "streamlit",
        # Compiled languages and build systems
        "go", "cargo", "rustc", "rustup", "make", "cmake", "ninja", "gcc", "g++", "cc",
        "meson", "mvn", "gradle", "ant", "sbt", "dotnet", "java", "javac", "kotlinc",
        "swift", "dart", "flutter", "zig", "bazel", "just", "task",
        # Other ecosystems
        "ruby", "bundle", "bundler", "rake", "rails", "php", "composer",
        "elixir", "mix", "lein", "stack", "cabal",
        # Containers and VCS (special-cased below)
        "docker", "docker-compose", "git",
        # Everyday shell utilities that stay inside the working directory
        "cd", "export", "source", ".", "echo", "printf", "cat", "ls", "pwd", "test", "[",
        "true", "false", "mkdir", "touch", "cp", "mv", "ln", "chmod", "head", "tail",
        "grep", "sed", "awk", "sort", "wc", "tar", "unzip", "gunzip", "curl", "wget",
        "http", "https", "date", "env", "sleep", "tee", "sh", "bash", "zsh", "dash", "time",
        "nohup",
    }
)  # fmt: skip

_PREFIX_WORDS = frozenset({"time", "nohup"})
_SHELLS = frozenset({"sh", "bash", "zsh", "dash"})
_SCRIPT_INTERPRETERS = frozenset({"python", "python3", "node", "perl", "ruby", "php"})

# Commands that start a server or watcher and normally never exit on their own.
_SERVER_PREFIXES: tuple[tuple[str, ...], ...] = (
    ("flask", "run"),
    ("uvicorn",),
    ("gunicorn",),
    ("hypercorn",),
    ("daphne",),
    ("rails", "server"),
    ("rails", "s"),
    ("php", "artisan", "serve"),
    ("docker", "compose", "up"),
    ("docker-compose", "up"),
    ("jekyll", "serve"),
    ("hugo", "server"),
    ("mkdocs", "serve"),
    ("streamlit", "run"),
    ("jupyter", "notebook"),
    ("jupyter", "lab"),
    ("python", "-m", "http.server"),
    ("python3", "-m", "http.server"),
    ("next", "dev"),
    ("nuxt", "dev"),
    ("ng", "serve"),
    ("vite", "dev"),
    ("vite", "preview"),
    ("webpack", "serve"),
)
# Maven and Gradle goals that start an application and keep it running.
_JAVA_BUILD_TOOLS = frozenset({"mvn", "mvnw", "gradle", "gradlew"})
_JAVA_SERVER_GOALS = frozenset(
    {
        "spring-boot:run", "bootRun", "bootTestRun", "quarkus:dev", "quarkusDev",
        "jetty:run", "tomcat:run", "tomcat7:run", "liberty:run", "micronaut:run",
    }
)  # fmt: skip
_PACKAGE_MANAGERS = frozenset({"npm", "pnpm", "yarn", "bun"})
_SERVER_SCRIPT_NAMES = frozenset({"start", "dev", "serve", "watch"})

_VERSION_FLAGS = frozenset({"--version", "-version", "version"})
_SHORT_VERSION_FLAG_TOOLS = frozenset(
    {"node", "npm", "pnpm", "yarn", "python", "python3", "ruby", "php", "docker", "git"}
)

_HARMLESS_DEVICES = frozenset({"/dev/null", "/dev/stdout", "/dev/stderr", "/dev/stdin"})
_REDIRECTS = frozenset({">", ">>", ">&", "&>", "&>>", "<", "<&", "<<", "<<<"})
_SEPARATORS = frozenset({"&&", "||", ";", ";;", "|", "|&", "&", "(", ")"})

_ENV_ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
_HEREDOC = re.compile(r"(?<!<)<<")
_SUBSTITUTION = re.compile(r"\$\(([^()]*)\)|`([^`]*)`")


# --------------------------------------------------------------------------
# Public API
# --------------------------------------------------------------------------


def classify(command: str, *, isolated: bool = False, depth: int = 0) -> Verdict:
    """Judge `command`.

    Args:
        command: One logical command, possibly chained with `&&`, `;` or `|`.
        isolated: True when installs cannot touch the host: running in Docker,
            or inside a virtualenv that was activated earlier. This is what
            turns `pip install` from UNSAFE into SAFE.
        depth: How many directories below the repository root the command runs.
            `..` is only a problem when it would climb out of the repository.
    """
    first_line = _drop_heredoc_body(command)
    outer, substitutions = _extract_substitutions(first_line)

    try:
        segments, redirect_targets = _split(outer)
    except ValueError:
        return Verdict(UNSAFE, "could not be parsed as a shell command")

    verdicts = [_check_redirect(target, depth) for target in redirect_targets]

    for segment in segments:
        argv = _strip_prefixes(segment.argv)
        verdicts.append(_classify_segment(argv, segment.piped_from_previous, isolated, depth))
        isolated = isolated or _activates_virtualenv(argv)
        depth = _depth_after(argv, depth)

    for inner in substitutions:
        verdicts.append(classify(inner, isolated=isolated, depth=depth))

    return _most_restrictive(verdicts)


def simple_commands(command: str) -> list[list[str]]:
    """The argument list of every simple command in `command`.

    Used by the diagnosis rules to ask "which tools does this step invoke?".
    Returns an empty list if the command cannot be tokenised.
    """
    outer, _ = _extract_substitutions(_drop_heredoc_body(command))
    try:
        segments, _ = _split(outer)
    except ValueError:
        return []
    return [argv for segment in segments if (argv := _strip_prefixes(segment.argv))]


def activates_virtualenv(command: str) -> bool:
    """True if any part of `command` is `source <dir>/activate`.

    This is the single definition of "activates a virtualenv" for callers that
    follow an environment from one step to the next, so they do not each grow
    their own regular expression for it.
    """
    return any(_activates_virtualenv(argv) for argv in simple_commands(command))


# --------------------------------------------------------------------------
# Splitting a command line into pieces
# --------------------------------------------------------------------------


def _drop_heredoc_body(command: str) -> str:
    """Keep only the first line of a here-document command.

    The lines after `<<EOF` are data for the program, not shell syntax, so
    tokenising them would produce nonsense (apostrophes in prose, for one).
    """
    first_line, newline, _ = command.partition("\n")
    return first_line if newline and _HEREDOC.search(first_line) else command


def _extract_substitutions(command: str) -> tuple[str, list[str]]:
    """Replace `$(...)` and backtick groups with a marker and collect their contents.

    The extracted commands are classified separately, so `echo $(sudo id)` is
    not waved through just because the outer command is `echo`.
    """
    inner_commands: list[str] = []

    def collect(match: re.Match[str]) -> str:
        inner_commands.append(match.group(1) or match.group(2))
        return "__substitution__"

    previous = None
    while previous != command:  # repeat so nested groups are peeled innermost first
        previous = command
        command = _SUBSTITUTION.sub(collect, command)
    return command, inner_commands


def _split(command: str) -> tuple[list[_Segment], list[str]]:
    """Tokenise `command` into simple commands plus the targets of redirections.

    Raises:
        ValueError: if quoting is unbalanced.
    """
    lexer = shlex.shlex(command, posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    tokens = list(lexer)

    segments: list[_Segment] = []
    redirect_targets: list[str] = []
    current: list[str] = []
    piped = False
    index = 0

    while index < len(tokens):
        token = tokens[index]
        if token in _SEPARATORS:
            if current:
                segments.append(_Segment(current, piped))
            current = []
            piped = token in ("|", "|&")
        elif token in _REDIRECTS:
            index += 1  # the next token is the redirect's target, not an argument
            if current and current[-1].isdigit():
                current.pop()  # the "2" in "2> file"
            if token not in ("<<", "<<<") and index < len(tokens):
                redirect_targets.append(tokens[index])
        else:
            current.append(token)
        index += 1

    if current:
        segments.append(_Segment(current, piped))
    return segments, redirect_targets


def _strip_prefixes(argv: list[str]) -> list[str]:
    """Drop leading `NAME=value`, `time`, `nohup` and `env` so the real command is first."""
    index = 0
    while index < len(argv):
        word = argv[index]
        if _ENV_ASSIGNMENT.match(word) or word in _PREFIX_WORDS or word == "env":
            index += 1
        else:
            break
    return argv[index:] if index else argv


# --------------------------------------------------------------------------
# Judging a single simple command
# --------------------------------------------------------------------------


def _classify_segment(argv: list[str], piped: bool, isolated: bool, depth: int) -> Verdict:
    if not argv:
        return Verdict(SAFE)  # only variable assignments, e.g. `FOO=bar`

    argv = [_canonical_name(argv[0]), *argv[1:]]
    name = argv[0]
    if name in ALWAYS_UNSAFE:
        return Verdict(UNSAFE, ALWAYS_UNSAFE[name])

    # `bash <(curl ...)` hides a download inside process substitution.
    if any(word.startswith(("<(", ">(")) for word in argv):
        return Verdict(UNSAFE, "uses process substitution")

    for argument in [name, *argv[1:]]:
        problem = _path_problem(argument, depth)
        if problem:
            return Verdict(UNSAFE, problem)

    if piped and _runs_piped_input(argv):
        return Verdict(UNSAFE, "feeds piped text into an interpreter")

    tool_problem = _tool_specific_problem(argv, isolated)
    if tool_problem:
        return Verdict(UNSAFE, tool_problem)

    if _is_version_check(argv):
        return Verdict(PREREQUISITE_CHECK)
    if _is_server(argv):
        return Verdict(LONG_RUNNING, "starts a long-running process")
    if name in SAFE_TOOLS or _is_repository_script(name):
        return Verdict(SAFE)
    return Verdict(UNSAFE, f"`{name}` is not a recognised build or setup tool")


def _canonical_name(name: str) -> str:
    """Treat `python3.12` as `python` and `pip3.11` as `pip`."""
    return re.sub(r"^(python|pip)[0-9.]+$", r"\1", name)


def _is_repository_script(name: str) -> bool:
    """A relative path such as `./setup.sh` or `bin/setup` runs the project's own code."""
    return "/" in name and not name.startswith("/")


def _runs_piped_input(argv: list[str]) -> bool:
    """True for `... | sh`, `... | bash -s`, or `... | python -`."""
    name = argv[0]
    if name in _SHELLS:
        return True
    return name in _SCRIPT_INTERPRETERS and (len(argv) == 1 or argv[1] == "-")


def _tool_specific_problem(argv: list[str], isolated: bool) -> str | None:
    name, rest = argv[0], argv[1:]

    if name in _SHELLS and _has_inline_script_flag(rest):
        return "runs an inline shell script that cannot be inspected"
    if name == "chmod" and any(flag in rest for flag in ("-R", "-r", "--recursive")):
        return "changes permissions recursively"
    if name in _PACKAGE_MANAGERS or name == "npx":
        return _node_problem(name, rest)
    if name in ("pip", "pip3"):
        return _pip_problem(rest, isolated)
    if name in ("python", "python3") and rest[:2] == ["-m", "pip"]:
        return _pip_problem(rest[2:], isolated)
    if name == "uv":
        return _uv_problem(rest, isolated)
    if name == "gem" and rest[:1] == ["install"] and not isolated:
        return "installing gems would modify the host Ruby"
    if name in ("http", "https") and "--offline" not in rest:
        return "HTTPie sends a real network request (only `--offline` is safe)"
    if name == "git":
        return _git_problem(rest)
    if name in ("docker", "docker-compose"):
        return _docker_problem(name, rest)
    return None


def _has_inline_script_flag(shell_arguments: list[str]) -> bool:
    """True for `-c`, `-lc`, `-ec` ... given to the shell itself.

    Only the flags before the script name count; anything after belongs to the
    script (`bash setup.sh -c config` is fine).
    """
    for argument in shell_arguments:
        if not argument.startswith("-"):
            return False
        if re.fullmatch(r"-[A-Za-z]*c[A-Za-z]*", argument):
            return True
    return False


def _wants_global_install(rest: list[str]) -> bool:
    if any(flag in rest for flag in ("-g", "--global", "--location=global")):
        return True
    if rest[:1] == ["global"]:  # `yarn global add ...`
        return True
    for position, argument in enumerate(rest[:-1]):
        if argument == "--location" and rest[position + 1] == "global":
            return True
    return False


def _node_problem(name: str, rest: list[str]) -> str | None:
    if _wants_global_install(rest):
        return "installs a package globally"
    if rest[:1] in (["publish"], ["login"], ["adduser"], ["logout"], ["link"]):
        return f"`{name} {rest[0]}` changes global or registry state"
    return None


def _pip_problem(rest: list[str], isolated: bool) -> str | None:
    if rest[:1] not in (["install"], ["uninstall"]):
        return None
    if "--break-system-packages" in rest or "--user" in rest:
        return "installs outside a virtual environment"
    if not isolated:
        return (
            "pip would install into the host Python (create and activate a venv, or use --docker)"
        )
    return None


def _uv_problem(rest: list[str], isolated: bool) -> str | None:
    if rest[:2] == ["tool", "install"]:
        return "installs a global command"
    if rest[:2] == ["pip", "install"] and not isolated:
        return "uv pip would install into the host Python (use a venv, or --docker)"
    return None


def _git_problem(rest: list[str]) -> str | None:
    if rest[:1] and rest[0] in {"push", "remote", "config", "credential", "clean", "reset"}:
        return f"`git {rest[0]}` changes repository or user state"
    return None


def _docker_problem(name: str, rest: list[str]) -> str | None:
    subcommand = rest[0] if rest else ""
    if name == "docker-compose" or (name == "docker" and subcommand in {"compose", "build"}):
        return None
    return "docker commands other than compose/build can reach the host"


def _is_version_check(argv: list[str]) -> bool:
    name, rest = argv[0], argv[1:]
    if name in {"which", "type"} or (name == "command" and rest[:1] == ["-v"]):
        return True
    if len(rest) != 1:
        return False
    if rest[0] in _VERSION_FLAGS:
        return True
    # `-v` means "verbose" for most tools (`pytest -v`), so only trust it for
    # tools where it is a well-known way to print the version.
    return rest[0] in {"-v", "-V"} and name in _SHORT_VERSION_FLAG_TOOLS


def _is_server(argv: list[str]) -> bool:
    name, rest = argv[0], argv[1:]
    if "--watch" in rest:
        return True
    if name in _PACKAGE_MANAGERS:
        script = rest[1] if rest[:1] == ["run"] and len(rest) > 1 else (rest[0] if rest else "")
        return script in _SERVER_SCRIPT_NAMES
    if PurePosixPath(name).name in _JAVA_BUILD_TOOLS and _JAVA_SERVER_GOALS & set(rest):
        return True
    if any("manage.py" in word for word in argv[:2]) and "runserver" in rest:
        return True
    return any(tuple(argv[: len(prefix)]) == prefix for prefix in _SERVER_PREFIXES)


# --------------------------------------------------------------------------
# Paths: the main way a README command can escape the temporary workspace
# --------------------------------------------------------------------------


def _path_problem(argument: str, depth: int) -> str | None:
    """Why `argument` would reach outside the repository, or None if it will not."""
    value = argument.split("=", 1)[1] if argument.startswith("-") and "=" in argument else argument
    if not value or value in _HARMLESS_DEVICES:
        return None
    if value.startswith("~") or "$HOME" in value or "${HOME}" in value:
        return "touches the home directory"
    if value.startswith("/") and not value.startswith("//"):
        return f"uses the absolute path {value}"
    if " " not in value and _climbs_out(value, depth):
        return "leaves the repository (..)"
    return None


def _check_redirect(target: str, depth: int) -> Verdict:
    """Judge where `> file`, `>> file` or `< file` points."""
    if target.isdigit() or target.startswith("&"):
        return Verdict(SAFE)  # a file descriptor, as in `2>&1`
    problem = _path_problem(target, depth)
    return Verdict(UNSAFE, f"redirects to a path that {problem}") if problem else Verdict(SAFE)


def _climbs_out(path: str, depth: int) -> bool:
    """True if walking `path` from `depth` levels below the root goes above the root."""
    level = depth
    for part in PurePosixPath(path).parts:
        if part == "..":
            level -= 1
            if level < 0:
                return True
        elif part != ".":
            level += 1
    return False


def _depth_after(argv: list[str], depth: int) -> int:
    """Track `cd` so `cd build && cmake ..` is understood to stay inside the repo."""
    if argv[:1] != ["cd"] or len(argv) != 2:
        return depth
    level = depth
    for part in PurePosixPath(argv[1]).parts:
        if part == "..":
            level = max(level - 1, 0)
        elif part != ".":
            level += 1
    return level


def _activates_virtualenv(argv: list[str]) -> bool:
    return (
        len(argv) == 2 and argv[0] in ("source", ".") and PurePosixPath(argv[1]).name == "activate"
    )


# --------------------------------------------------------------------------
# Combining verdicts
# --------------------------------------------------------------------------

_RESTRICTIVENESS = {UNSAFE: 3, LONG_RUNNING: 2, SAFE: 1, PREREQUISITE_CHECK: 0}


def _most_restrictive(verdicts: list[Verdict]) -> Verdict:
    if not verdicts:
        return Verdict(SAFE)
    return max(verdicts, key=lambda verdict: _RESTRICTIVENESS[verdict.classification])
