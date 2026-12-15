"""Run a README check from start to finish.

This is the orchestration layer: it has no terminal or CLI concerns, so it can
be called from tests (or another program) just as easily as from the command line.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from .classifier import Verdict, activates_virtualenv, classify, simple_commands
from .config import CONFIG_FILENAME, Config, load_config
from .diagnose import DiagnosisContext, diagnose
from .models import Classification, Report, Status, Step, StepResult
from .parser import find_readme, has_placeholder, parse_readme
from .precheck import precheck
from .runner import RunLimits, run_step
from .session import Session, strip_checkout_prefix
from .workspace import Workspace, create_workspace

DEFAULT_TIMEOUT = 120
DEFAULT_LONG_RUNNING_TIMEOUT = 15

_SKIPPED_STATUSES = frozenset(
    {Status.SKIPPED_UNSAFE, Status.SKIPPED_PLACEHOLDER, Status.SKIPPED_CONFIG}
)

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

        if has_placeholder(command):
            reason = "contains a placeholder the reader is meant to replace"
            return StepResult(step, Status.SKIPPED_PLACEHOLDER, reason=reason), False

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
        if result.failed:
            result.diagnoses = diagnose(
                DiagnosisContext(
                    step=step,
                    output=f"{result.stdout}\n{result.stderr}",
                    repo=self._workspace.repo,
                    cwd=cwd,
                    readme=self._readme_text,
                    all_steps=self._all_steps,
                    step_index=self._positions.get(id(step), 0),
                )
            )
        return result


def _is_project_work(step: Step) -> bool:
    """Version checks pass trivially, so they do not count as the first real success."""
    return step.classification is not Classification.PREREQUISITE_CHECK


def _changes_directory(command: str) -> bool:
    return any(argv[0] == "cd" for argv in simple_commands(command))
