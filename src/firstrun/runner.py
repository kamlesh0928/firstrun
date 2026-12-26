"""Execute one README step and report how it went."""

from __future__ import annotations

import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import time
import uuid
from collections.abc import Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path

from .models import MAX_CAPTURED_OUTPUT, Classification, Status, Step, StepResult
from .runtimes import required_version
from .session import Session
from .workspace import Workspace

# Only these variables are inherited from the user's environment. Everything
# else, tokens and cloud credentials above all, is dropped by default. An
# allow-list is safer than trying to recognise secret-looking names.
PASSTHROUGH_ENV = frozenset(
    {
        "PATH", "LANG", "LC_ALL", "TERM",
        "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "http_proxy", "https_proxy", "no_proxy",
        # Paths to public CA bundles. Behind a TLS-inspecting proxy, tools cannot
        # reach their package registry without them. They are not secrets.
        "SSL_CERT_FILE", "SSL_CERT_DIR", "NODE_EXTRA_CA_CERTS", "REQUESTS_CA_BUNDLE",
        "CURL_CA_BUNDLE", "GIT_SSL_CAINFO", "CARGO_HTTP_CAINFO", "PIP_CERT",
    }
)  # fmt: skip

# After killing a process group, wait this long for its output pipes to close.
_DRAIN_TIMEOUT_SECONDS = 5

_CONTAINER_WORKSPACE = "/workspace"

# README steps are written for bash (`source`, `[[ ]]`, and so on), but the
# container's `sh` is often dash, which lacks those. Run the step with bash when
# the image has it and fall back to `sh` otherwise. The step arrives as `$1`, so
# it is passed through untouched with no extra quoting.
_SHELL_PICKER = (
    'if command -v bash >/dev/null 2>&1; then exec bash -c "$1"; else exec sh -c "$1"; fi'
)

# `node server.js` and `python app.py` cannot be recognised as servers from the
# command alone. If one is still running at the time limit *and* has printed a
# startup message, it is a working server rather than a hung process.
_SERVER_BANNER = re.compile(
    r"(?:listening|running|started|serving|available)\b[^\n]{0,60}"
    r"(?:port\s*\d{2,5}|:\d{2,5}\b|localhost|127\.0\.0\.1|0\.0\.0\.0)"
    r"|https?://(?:localhost|127\.0\.0\.1|0\.0\.0\.0)[:/]",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class RunLimits:
    """How long a step may run before firstrun gives up on it."""

    timeout: int
    long_running_timeout: int


def build_environment(
    home: Path, extra: Mapping[str, str] | None = None, inherit: Sequence[str] = ()
) -> dict[str, str]:
    """A minimal environment for child processes, with a private HOME.

    `inherit` names additional host variables the user explicitly chose to pass on.
    """
    allowed = PASSTHROUGH_ENV | set(inherit)
    environment = {name: value for name, value in os.environ.items() if name in allowed}
    environment["HOME"] = str(home)
    environment.update(extra or {})
    return environment


def docker_image(repo: Path) -> str:
    """Pick a container image that matches the project's language and version."""
    if any((repo / name).exists() for name in ("pom.xml", "mvnw")):
        return "maven:3-eclipse-temurin-21"  # has `mvn`; `./mvnw` works too
    if any((repo / name).exists() for name in ("build.gradle", "build.gradle.kts", "gradlew")):
        return "gradle:jdk21"
    if (repo / "package.json").exists():
        requirement = required_version(repo, "node")
        return f"node:{requirement.version[0] if requirement else 20}"

    python_markers = ("pyproject.toml", "requirements.txt", "setup.py", "Pipfile")
    if any((repo / name).exists() for name in python_markers):
        requirement = required_version(repo, "python")
        if requirement and len(requirement.version) >= 2:
            return f"python:{requirement.version[0]}.{requirement.version[1]}"
        return "python:3.11"

    if (repo / "go.mod").exists():
        requirement = required_version(repo, "go")
        if requirement and len(requirement.version) >= 2:
            return f"golang:{requirement.version[0]}.{requirement.version[1]}"
        return "golang:1.22"

    if (repo / "Cargo.toml").exists():
        return "rust:1"
    return "ubuntu:24.04"


def build_docker_command(
    command: str, *, image: str, container_name: str, session: Session
) -> list[str]:
    """The `docker run` invocation for one step.

    Only the repository is mounted. The container runs as the invoking user so
    files it creates stay deletable, and uses /tmp as HOME because the image's
    own home directory is not writable for an arbitrary uid.
    """
    relative_cwd = session.cwd.relative_to(session.repo).as_posix()
    working_dir = (
        _CONTAINER_WORKSPACE if relative_cwd == "." else f"{_CONTAINER_WORKSPACE}/{relative_cwd}"
    )

    arguments = ["docker", "run", "--rm", "--name", container_name]
    # Run as the invoking user so files the container creates stay deletable.
    # `sys.platform` (not `os.name`) so type checkers know these calls are POSIX-only.
    if sys.platform != "win32":
        arguments += ["--user", f"{os.getuid()}:{os.getgid()}"]
    arguments += ["-v", f"{session.repo}:{_CONTAINER_WORKSPACE}", "-w", working_dir]
    arguments += ["-e", "HOME=/tmp"]
    for name, value in session.env.items():
        arguments += ["-e", f"{name}={value}"]

    if session.virtualenv is not None:
        venv = session.virtualenv.relative_to(session.repo).as_posix()
        activate = f"{_CONTAINER_WORKSPACE}/{venv}/bin/activate"
        command = f". {shlex.quote(activate)} && {command}"
    return [*arguments, image, "sh", "-c", _SHELL_PICKER, "firstrun", command]


def run_step(
    step: Step,
    command: str,
    *,
    session: Session,
    workspace: Workspace,
    limits: RunLimits,
    docker: bool = False,
    inherit_env: Sequence[str] = (),
) -> StepResult:
    """Run `command` for `step` in the workspace and capture the outcome.

    `command` is passed separately because the caller may have trimmed it (for
    example by dropping a leading `git clone`).
    """
    long_running = step.classification is Classification.LONG_RUNNING
    time_limit = limits.long_running_timeout if long_running else limits.timeout

    container_name = f"firstrun-{uuid.uuid4().hex[:12]}" if docker else None
    if container_name:
        invocation = build_docker_command(
            command,
            image=docker_image(session.repo),
            container_name=container_name,
            session=session,
        )
        environment = None  # the docker client itself needs the normal environment
    else:
        shell = "bash" if shutil.which("bash") else "/bin/sh"
        invocation = [shell, "-c", command]
        environment = session.environment(build_environment(workspace.home, inherit=inherit_env))

    started = time.monotonic()
    process = subprocess.Popen(
        invocation,
        cwd=session.cwd,
        env=environment,
        stdin=subprocess.DEVNULL,  # a README step must never wait for keyboard input
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        encoding="utf-8",
        errors="replace",  # tools sometimes print bytes that are not valid UTF-8
        start_new_session=sys.platform
        != "win32",  # own process group, so we can kill descendants too
    )

    try:
        stdout, stderr = process.communicate(timeout=time_limit)
    except subprocess.TimeoutExpired:
        _terminate(process, container_name)
        stdout, stderr = _drain(process)
        if docker:
            stderr = strip_docker_noise(stderr)
        return _timed_out(step, started, stdout, stderr, long_running, time_limit)
    except KeyboardInterrupt:
        _terminate(process, container_name)
        _drain(process)
        raise

    status = Status.PASS if process.returncode == 0 else Status.FAIL
    if docker:
        stderr = strip_docker_noise(stderr)
    return StepResult(step, status, time.monotonic() - started, _tail(stdout), _tail(stderr))


def _timed_out(
    step: Step, started: float, stdout: str, stderr: str, long_running: bool, seconds: int
) -> StepResult:
    """Build the result for a step that was still running at its time limit."""
    if long_running:
        # A server that is still up after the grace period is what "it works" looks like.
        status, reason = Status.PASS, f"process stayed alive for {seconds}s"
    elif _SERVER_BANNER.search(f"{stdout}\n{stderr}"):
        status = Status.PASS
        reason = f"looks like a server: printed a startup message, still running after {seconds}s"
    else:
        status = Status.TIMEOUT
        reason = f"timed out after {seconds}s; rerun with --timeout {seconds * 4} to be sure"

    return StepResult(
        step,
        status,
        time.monotonic() - started,
        _tail(stdout),
        _tail(stderr),
        reason=reason,
    )


def _terminate(process: subprocess.Popen[str], container_name: str | None) -> None:
    """Stop the step and everything it started."""
    if container_name:
        # Killing the `docker` client does not stop the container it launched.
        with suppress(OSError, subprocess.TimeoutExpired):
            subprocess.run(
                ["docker", "kill", container_name], capture_output=True, check=False, timeout=15
            )
    if sys.platform == "win32":
        process.kill()
        return
    with suppress(ProcessLookupError, PermissionError):
        os.killpg(process.pid, signal.SIGKILL)


def _drain(process: subprocess.Popen[str]) -> tuple[str, str]:
    """Collect whatever output remains after a kill, without risking a hang.

    A daemonised grandchild can keep the output pipes open after its group is
    killed; rather than wait for it forever, give up on the output.
    """
    try:
        return process.communicate(timeout=_DRAIN_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        for stream in (process.stdout, process.stderr):
            if stream:
                stream.close()
        return "", ""


_DOCKER_NOISE = re.compile(
    r"^(?:Unable to find image .* locally"
    r"|[\w./-]+: Pulling from .*"
    r"|[0-9a-f]{6,}: (?:Pulling fs layer|Waiting|Verifying Checksum|Download complete"
    r"|Pull complete|Already exists|Extracting.*|Downloading.*)"
    r"|Digest: sha256:.*"
    r"|Status: (?:Downloaded newer image|Image is up to date).*)\s*$"
)


def strip_docker_noise(text: str) -> str:
    """Remove `docker run`'s image-pull progress so it cannot bury the real error."""
    return "\n".join(line for line in text.splitlines() if not _DOCKER_NOISE.match(line))


def _tail(text: str) -> str:
    """The last MAX_CAPTURED_OUTPUT characters, where errors usually are."""
    return text[-MAX_CAPTURED_OUTPUT:]
