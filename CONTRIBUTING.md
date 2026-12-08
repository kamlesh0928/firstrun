# Contributing

## Setup

```sh
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
```

Before opening a pull request, all four of these must pass:

```sh
pytest
ruff check .
ruff format --check .
mypy
mypy --platform win32   # POSIX-only calls must be guarded with sys.platform
```

## How the code is organised

| Module | Responsibility |
|---|---|
| `workspace.py` | Clone or copy the target into a temporary directory |
| `parser.py` | README Markdown to a list of `Step`s |
| `classifier.py` | Is this command safe to run? Rule tables at the top of the file |
| `session.py` | `cd`, `export` and virtualenv state carried between steps |
| `runner.py` | Run one step: environment, timeouts, process-group kill, Docker |
| `diagnose.py` | Rules that explain why a step failed |
| `precheck.py` | Static README checks that need no execution |
| `checker.py` | Orchestration: ties the modules above together |
| `report.py` | Terminal, Markdown and JSON output |
| `cli.py` | Argument parsing and printing only |

`checker.py` has no terminal code and `cli.py` has no logic, so most behaviour can be
tested by calling `run_check()` directly.

## Adding a diagnosis rule

1. Write a function in `diagnose.py` that takes a `DiagnosisContext` and returns a
   `Diagnosis` or `None`.
2. Add it to `RULES`.
3. Test it in `tests/test_diagnose.py` with a **realistic** error message (copy one from a
   real failure) and with at least one near-miss that must *not* match.

Return `readme_fix=None` when the README is fine and the machine is the problem. Do not
tell people to edit docs that are already correct.

## Adding a tool to the classifier

Edit the tables at the top of `classifier.py` (`SAFE_TOOLS`, `ALWAYS_UNSAFE`). If the tool
has dangerous subcommands, add a check in `_tool_specific_problem`. Every new rule needs a
test in `tests/test_classifier.py`, and any change that *relaxes* a rule needs a test
showing what stays blocked.

## Ground rules

- Never run anything outside the temporary workspace unless `--unsafe` was passed.
- No network access except what the README's own commands do, and no telemetry.
- Comments explain *why*, not *what*.
- Fixtures under `tests/fixtures` must run offline and quickly.
