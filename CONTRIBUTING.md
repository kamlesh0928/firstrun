# Contributing

Thanks for considering a contribution. Bug reports, focused fixes, documentation improvements, and tests are all welcome.

## Set up the project

Python 3.11 or newer is required. The command runner uses a POSIX shell, so use Linux, macOS, or WSL. On native Windows, firstrun itself runs only with `--docker`, and the test suite is meant to be run from WSL.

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
| `dependencies.py` | Read the packages a project declares (`pyproject.toml`, `requirements*.txt`, `package.json`) |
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

## Check firstrun with firstrun

The README's setup instructions are part of the product, so check them too:

```sh
firstrun check .
```

A change to how steps run (`session.py`, `runner.py`, `checker.py`) should also be tried on a real README, with and without `--docker` when you can.

## Releasing

Releases are published to PyPI by `.github/workflows/publish.yml` when a `v*` tag is pushed. PyPI never accepts the same version twice, so check each item first.

1. Choose the next version: a patch bump (`0.1.2` to `0.1.3`) for fixes, a minor bump (`0.1.x` to `0.2.0`) for new features.
2. Set `__version__` in `src/firstrun/__init__.py`. It is the only place the version lives.
3. Move the `Unreleased` entries in `CHANGELOG.md` under a new dated heading and update the compare links at the bottom.
4. Update version numbers shown to users: the GitHub Action example in `README.md` and the placeholder in `.github/ISSUE_TEMPLATE/bug_report.yml`.
5. Run the checks from "Set up the project" and merge to `main`.
6. Tag and push: `git tag v0.1.3 && git push origin v0.1.3`. The workflow stops if the tag and `__version__` disagree.

## Pull requests

Open a focused pull request with a clear summary, the reason for the change, and the checks you ran. For larger behavior or API changes, open an issue first so maintainers can discuss the shape of the change.
