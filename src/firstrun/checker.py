"""Run a README check from start to finish.

This is the orchestration layer: it has no terminal or CLI concerns, so it can
be called from tests (or another program) just as easily as from the command line.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from .classifier import Verdict, activates_virtualenv, classify, simple_commands
from .config import CONFIG_FILENAME, Config, load_config
from .dependencies import normalise, project_names
from .diagnose import DiagnosisContext, diagnose
from .models import Classification, Diagnosis, Report, Status, Step, StepResult
from .parser import find_readme, has_placeholder, parse_readme
from .precheck import precheck
from .runner import RunLimits, run_step
from .session import Session, strip_checkout_prefix
from .workspace import Workspace, create_workspace

DEFAULT_TIMEOUT = 120
DEFAULT_LONG_RUNNING_TIMEOUT = 15

_SKIPPED_STATUSES = frozenset(
    {
        Status.SKIPPED_UNSAFE,
        Status.SKIPPED_PLACEHOLDER,
        Status.SKIPPED_CONFIG,
        Status.SKIPPED_OPTIONAL,
        Status.SKIPPED_README_FILE,
        Status.SKIPPED_DOCKER,
        Status.SKIPPED_PUBLISHED,
    }
)

# A heading such as "Deploy your app (optional)" marks steps nobody has to follow.
_OPTIONAL_HEADING = re.compile(r"\boptional\b", re.IGNORECASE)
_CONTAINER_TOOLS = frozenset({"docker", "docker-compose", "podman"})
# Build goals that talk to a container engine (the Docker socket) to build an image.
_IMAGE_BUILD_GOALS = frozenset(
    {
        "spring-boot:build-image",
        "build-image",
        "bootBuildImage",
        "jib:dockerBuild",
        "jibDockerBuild",
    }
)

# `<tool> <subcommand>` pairs that add a package from a registry.
_ADD_PACKAGE = {
    "npm": {"install", "i", "add"},
    "pnpm": {"add", "install", "i"},
    "yarn": {"add"},
    "bun": {"add", "install", "i"},
    "deno": {"add", "install"},
    "pip": {"install"},
    "pip3": {"install"},
    "uv": {"add"},
    "poetry": {"add"},
    "cargo": {"install", "add", "binstall"},
    "composer": {"require"},
    "gem": {"install"},
    "go": {"get", "install"},
}

ConfirmUnsafe = Callable[[Sequence[Step]], bool]
ProgressCallback = Callable[[int, int, StepResult], None]


@dataclass(frozen=True, slots=True)
class CheckOptions:
    """Settings for one run. `None` means "not given on the command line"."""

    target: str
    docker: bool = False
    timeout: int | None = None
    long_running_timeout: int | None = None
    allow_unsafe: bool = False
    section: str | None = None
    config_path: Path | None = None
    keep_workdir: bool = False
    pass_env: tuple[str, ...] = ()
    include_optional: bool = False


def run_check(
    options: CheckOptions,
    *,
    confirm_unsafe: ConfirmUnsafe = lambda steps: False,
    progress: ProgressCallback | None = None,
) -> Report:
    """Prepare a workspace, run the README's commands, and build a report.

    Args:
        options: What to check and how.
        confirm_unsafe: Called once, before anything runs, if `allow_unsafe` is
            set and some steps are classified UNSAFE. Return True to run them.
        progress: Called after every step with (index, total, result).
    """
    started = time.monotonic()

    # Fail on a bad --config before spending time on a clone.
    explicit_config = (
        load_config(options.config_path, required=True) if options.config_path else None
    )

    workspace = create_workspace(options.target)
    try:
        config = explicit_config or load_config(workspace.repo / CONFIG_FILENAME)
        report = _check(options, config, workspace, confirm_unsafe, progress)
    finally:
        if not options.keep_workdir:
            workspace.cleanup()

    report.total_runtime = time.monotonic() - started
    if options.keep_workdir:
        report.kept_workspace = workspace.repo
    return report


def _check(
    options: CheckOptions,
    config: Config,
    workspace: Workspace,
    confirm_unsafe: ConfirmUnsafe,
    progress: ProgressCallback | None,
) -> Report:
    readme = find_readme(workspace.repo)
    text = readme.path.read_text(encoding="utf-8", errors="replace")
    all_steps = parse_readme(text)
    steps = _select_sections(all_steps, options.section, config)

    warnings = [readme.warning] if readme.warning else []
    warnings += precheck(workspace.repo, text, all_steps)
    if not steps:
        warnings.append("No shell commands were found to run.")

    allow_unsafe = _resolve_unsafe_permission(options, steps, confirm_unsafe, warnings)
    executor = _Executor(
        options=options,
        config=config,
        workspace=workspace,
        readme_text=text,
        all_steps=all_steps,
        allow_unsafe=allow_unsafe,
    )
    results, first_success = executor.run(steps, progress)
    return Report(
        source=options.target,
        results=results,
        warnings=warnings,
        time_to_first_success=first_success,
    )


def _select_sections(steps: list[Step], section: str | None, config: Config) -> list[Step]:
    """Apply `--section` (or the config's `sections`) as a case-insensitive substring filter."""
    wanted = [section] if section else list(config.sections)
    if not wanted:
        return steps
    return [
        step for step in steps if any(name.casefold() in step.section.casefold() for name in wanted)
    ]


def _resolve_unsafe_permission(
    options: CheckOptions,
    steps: Sequence[Step],
    confirm_unsafe: ConfirmUnsafe,
    warnings: list[str],
) -> bool:
    """Ask once, up front, whether UNSAFE steps may run."""
    if not options.allow_unsafe:
        return False
    risky = _preflight_unsafe(steps, options.docker)
    if not risky or confirm_unsafe(risky):
        return True
    warnings.append("Unsafe steps were not confirmed and will be skipped.")
    return False


def _preflight_unsafe(steps: Sequence[Step], docker: bool) -> list[Step]:
    """Which steps would be UNSAFE, following venv activation the way a real run would."""
    risky: list[Step] = []
    isolated = docker
    for step in steps:
        if classify(step.command, isolated=isolated).classification is Classification.UNSAFE:
            risky.append(step)
        if activates_virtualenv(step.command):
            isolated = True
    return risky


class _Executor:
    """Runs steps in order, carrying session state and tracking failures."""

    def __init__(
        self,
        *,
        options: CheckOptions,
        config: Config,
        workspace: Workspace,
        readme_text: str,
        all_steps: Sequence[Step],
        allow_unsafe: bool,
    ) -> None:
        self._options = options
        self._config = config
        self._workspace = workspace
        self._readme_text = readme_text
        self._all_steps = all_steps
        self._positions = {id(step): index for index, step in enumerate(all_steps)}
        self._allow_unsafe = allow_unsafe
        self._session = Session(workspace.repo, config.env)
        self._published_names = project_names(workspace.repo)
        self._failed_sections: set[str] = set()
        self._unknown_directory_sections: set[str] = set()

    def run(
        self, steps: Sequence[Step], progress: ProgressCallback | None
    ) -> tuple[list[StepResult], float | None]:
        results: list[StepResult] = []
        first_success: float | None = None
        began = time.monotonic()

        for number, step in enumerate(steps, start=1):
            result, executed = self._handle(step)
            results.append(result)

            if result.failed:
                self._failed_sections.add(step.section)
            elif executed and first_success is None and _is_project_work(step):
                first_success = time.monotonic() - began

            if progress:
                progress(number, len(steps), result)
        return results, first_success

    def _handle(self, step: Step) -> tuple[StepResult, bool]:
        """Decide what to do with one step. Returns (result, whether a process ran)."""
        result, executed = self._decide(step)
        if result.status in _SKIPPED_STATUSES and _changes_directory(step.command):
            # We no longer know where the README expects to be, so the steps that
            # follow would run in the wrong place and fail (or pass) misleadingly.
            self._unknown_directory_sections.add(step.section)
        return result, executed

    def _decide(self, step: Step) -> tuple[StepResult, bool]:
        command = step.command

        if self._config.should_skip(command):
            return StepResult(
                step, Status.SKIPPED_CONFIG, reason="listed in `skip` in the config"
            ), False

        checkout = strip_checkout_prefix(command)
        if checkout:
            self._session.remember_checkout(checkout.directory)
            if not checkout.remainder:
                reason = "firstrun already provides a checkout of the repository"
                return StepResult(step, Status.SKIPPED_CHECKOUT, reason=reason), False
            command = checkout.remainder

        if _OPTIONAL_HEADING.search(step.section) and not self._options.include_optional:
            reason = "under an optional section; pass --include-optional to run it"
            return StepResult(step, Status.SKIPPED_OPTIONAL, reason=reason), False

        if has_placeholder(command):
            reason = "contains a placeholder the reader is meant to replace"
            return StepResult(step, Status.SKIPPED_PLACEHOLDER, reason=reason), False

        missing = self._missing_readme_files(step)
        if missing:
            reason = (
                f"uses {', '.join(missing)}, which the README only shows in a code block; "
                "firstrun does not create files from code blocks"
            )
            return StepResult(step, Status.SKIPPED_README_FILE, reason=reason), False

        if self._options.docker and _needs_container_engine(command):
            reason = (
                "needs a container engine, which is not available inside the --docker "
                "container; rerun without --docker to check this step"
            )
            return StepResult(step, Status.SKIPPED_DOCKER, reason=reason), False

        if _installs_published_project(command, self._published_names):
            reason = (
                "installs the released package from its registry, not this checkout; "
                "the instruction is for people using the project, so it is not run"
            )
            return StepResult(step, Status.SKIPPED_PUBLISHED, reason=reason), False

        verdict = self._classify(command)
        step.classification = verdict.classification
        if verdict.classification is Classification.UNSAFE and not self._allow_unsafe:
            reason = verdict.reason or "classified as unsafe"
            return StepResult(
                step, Status.SKIPPED_UNSAFE, reason=f"{reason}; pass --unsafe to run it"
            ), False

        if step.section in self._unknown_directory_sections:
            reason = "an earlier skipped step changes directory, so the location is unknown"
            return StepResult(step, Status.NOT_RUN, reason=reason), False

        if step.section in self._failed_sections and (
            verdict.classification is not Classification.PREREQUISITE_CHECK
        ):
            return StepResult(
                step, Status.NOT_RUN, reason="an earlier step in this section failed"
            ), False

        change = self._session.apply(command)
        if change is not None:
            return StepResult(step, Status.PASS, reason=change), False

        result = self._execute(step, command)
        if result.status is Status.PASS:
            # The command ran in a shell that has already exited. Keep any `cd`,
            # `export` or venv activation it contained for the steps that follow.
            self._session.record_success(command)
        return result, True

    def _missing_readme_files(self, step: Step) -> list[str]:
        """Files this step needs that exist only as a code listing in the README."""
        return [
            name
            for name in step.readme_files
            if not (self._session.cwd / name).exists()
            and not (self._workspace.repo / name).exists()
        ]

    def _classify(self, command: str) -> Verdict:
        return classify(
            command,
            isolated=self._options.docker or self._session.isolated,
            depth=self._session.depth,
        )

    def _execute(self, step: Step, command: str) -> StepResult:
        limits = RunLimits(
            timeout=self._config.step_timeouts.get(
                step.command, self._options.timeout or self._config.timeout or DEFAULT_TIMEOUT
            ),
            long_running_timeout=(
                self._options.long_running_timeout
                or self._config.long_running_timeout
                or DEFAULT_LONG_RUNNING_TIMEOUT
            ),
        )
        cwd = self._session.cwd
        result = run_step(
            step,
            command,
            session=self._session,
            workspace=self._workspace,
            limits=limits,
            docker=self._options.docker,
            inherit_env=(*self._config.pass_env, *self._options.pass_env),
        )
        if result.status is Status.TIMEOUT:
            # Running out of time says nothing about whether the README is right.
            limit = limits.timeout
            result.diagnoses = [
                Diagnosis(
                    "Inconclusive: the step was still running",
                    f"It had not finished after {limit}s. It may simply be slow "
                    f"(a large install or build), so this does not show the README is wrong. "
                    f"Rerun with a larger limit, for example --timeout {limit * 4}.",
                )
            ]
        elif result.failed:
            result.diagnoses = diagnose(
                DiagnosisContext(
                    step=step,
                    output=f"{result.stdout}\n{result.stderr}",
                    repo=self._workspace.repo,
                    cwd=cwd,
                    readme=self._readme_text,
                    all_steps=self._all_steps,
                    step_index=self._positions.get(id(step), 0),
                    docker=self._options.docker,
                    # The host's Python or Node says nothing about the container's.
                    **({"probe_version": _no_probe} if self._options.docker else {}),
                )
            )
        return result


def _needs_container_engine(command: str) -> bool:
    return any(
        argv[0] in _CONTAINER_TOOLS or _IMAGE_BUILD_GOALS & set(argv[1:])
        for argv in simple_commands(command)
    )


def _installs_published_project(command: str, names: set[str]) -> bool:
    """Is this `npm install axios` / `pip install requests` run inside axios / requests itself?

    Such a line tells *users* how to get the released package. Running it in the
    checkout installs a different copy (or, for `yarn add axios`, adds the project
    to its own dependencies), which proves nothing about the README's setup steps.
    """
    if not names:
        return False
    for original in simple_commands(command):
        is_pip_module = original[0] in ("python", "python3") and original[1:3] == ["-m", "pip"]
        argv = ["pip", *original[3:]] if is_pip_module else original
        subcommands = _ADD_PACKAGE.get(argv[0])
        if not subcommands:
            continue
        rest = argv[1:]
        if argv[0] == "uv" and rest[:2] == ["pip", "install"]:
            rest = rest[1:]
        if argv[0] == "go":
            if (
                rest[:1]
                and rest[0] in subcommands
                and any(
                    _module_name(word) in names for word in rest[1:] if not word.startswith("-")
                )
            ):
                return True
            continue
        if (
            rest[:1]
            and rest[0] in subcommands
            and any(_package_name(word) in names for word in rest[1:] if not word.startswith("-"))
        ):
            return True
    return False


def _package_name(spec: str) -> str:
    """`axios@1.2`, `requests[security]>=2`, `npm:axios` -> the bare, normalised name."""
    spec = spec.removeprefix("npm:")
    scoped = spec.startswith("@")
    base = re.split(r"[=<>~!\[;]", spec.lstrip("@"))[0].split("@")[0]
    return normalise(("@" if scoped else "") + base)


def _module_name(spec: str) -> str:
    return normalise(spec.split("@")[0])


def _no_probe(runtime: str) -> None:
    return None


def _is_project_work(step: Step) -> bool:
    """Version checks pass trivially, so they do not count as the first real success."""
    return step.classification is not Classification.PREREQUISITE_CHECK


def _changes_directory(command: str) -> bool:
    return any(argv[0] == "cd" for argv in simple_commands(command))
