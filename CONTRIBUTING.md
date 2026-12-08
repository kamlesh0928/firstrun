# Contributing

Thanks for considering a contribution. Bug reports, focused fixes, documentation improvements, and tests are all welcome.

## Set up the project

Python 3.11 or newer is required. The command runner uses a POSIX shell, so use Linux, macOS, or WSL (native Windows is supported only with Docker).

```sh
python -m venv .venv
source .venv/bin/activate
python -m pip install -e ".[dev]"
```

Before opening a pull request, run:

```sh
pytest
ruff check .
ruff format --check .
mypy
mypy --platform win32
```

## How the code is organised

| Module | Responsibility |
|---|---|
| `workspace.py` | Clone or copy the target into a temporary workspace |
| `parser.py` | README Markdown to a list of `Step`s |
| `classifier.py` | Decide which commands may run automatically |
| `session.py` | Carry `cd`, environment, and virtualenv state between steps |
| `runner.py` | Run a step with environment isolation, timeouts, and optional Docker |
| `diagnose.py` | Explain common failures using deterministic rules |
| `precheck.py` | Static README checks that do not execute commands |
| `checker.py` | Orchestrate a run and return a structured `Report` |
| `report.py` | Render terminal, Markdown, and JSON reports |
| `cli.py` | Command-line arguments and user-facing output |

The supported library entry point is `firstrun.run_check(CheckOptions(...))`. The CLI is a thin wrapper around the same checker. Keep terminal concerns in `cli.py` and report rendering in `report.py`.

## Add a diagnosis rule

1. Add a function to `diagnose.py` that takes a `DiagnosisContext` and returns a `Diagnosis` or `None`.
2. Add it to `RULES`.
3. In `tests/test_diagnose.py`, cover a realistic error and a near-miss that must not match.

Use `readme_fix=None` when the machine is the problem and the README is already accurate.

## Update the command classifier

Edit the rule tables near the top of `classifier.py`. If a tool has risky subcommands, add a check in `_tool_specific_problem`. Cover each new rule in `tests/test_classifier.py`; if a change allows a command that used to be blocked, include a test showing what remains blocked.

## Ground rules

- Keep execution inside the temporary workspace unless the user explicitly opts into unsafe commands.
- The classifier is an accident-prevention guardrail, not a security sandbox. Be conservative when changing it.
- Keep fixtures offline and fast.
- Add tests for behavior changes and update the changelog for user-visible changes.
- Comments should explain why a decision exists, not restate the code.

## Pull requests

Open a focused pull request with a clear summary, the reason for the change, and the checks you ran. For larger behavior or API changes, open an issue first so maintainers can discuss the shape of the change.
