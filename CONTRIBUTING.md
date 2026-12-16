# Contributing to firstrun

Thank you for considering a contribution. Bug reports, focused fixes, documentation
improvements and tests are all welcome.

- **Found a bug or have an idea?** [Open an issue](https://github.com/kamlesh0928/firstrun/issues/new/choose).
- **Found a security problem?** Do not open a public issue. See [SECURITY.md](SECURITY.md).
- **Planning a larger change?** Open an issue first, so we can agree on the shape of it before
  you spend time on code.

## Set up the project

You need **Python 3.11 or newer** and Git.

**Linux, macOS or WSL**

```sh
git clone https://github.com/kamlesh0928/firstrun.git
cd firstrun
python -m venv .venv && source .venv/bin/activate
python -m pip install -e ".[dev]"
```

**Windows (PowerShell)**

```powershell
git clone https://github.com/kamlesh0928/firstrun.git
cd firstrun
python -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]"
```

If PowerShell refuses to run the activation script, run
`Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` once and try again.

> **Note:** firstrun runs README commands in a POSIX shell, so tests that execute real
> commands are skipped on native Windows. Most of the suite still runs there. For the full
> suite, use WSL.

## Run the checks

Run these before opening a pull request. CI runs the same commands on Python 3.11 to 3.14.

```sh
pytest
ruff check .
ruff format --check .
mypy
mypy --platform win32
```

`ruff format .` fixes formatting problems automatically.

You can also check the project's own README with firstrun:

```sh
firstrun check .
```

A change to how steps run (`session.py`, `runner.py` or `checker.py`) should also be tried
on a real README, with and without `--docker` when you can.

## How the code is organised

| Module | Responsibility |
|---|---|
| `workspace.py` | Clone or copy the target into a temporary workspace |
| `parser.py` | README Markdown to a list of `Step`s |
| `classifier.py` | Decide which commands may run automatically |
| `session.py` | Carry `cd`, environment and virtualenv state between steps |
| `runner.py` | Run a step with environment isolation, timeouts and optional Docker |
| `dependencies.py` | Read the packages a project declares (`pyproject.toml`, `requirements*.txt`, `package.json`) |
| `diagnose.py` | Explain common failures using deterministic rules |
| `precheck.py` | Static README checks that do not execute commands |
| `checker.py` | Orchestrate a run and return a structured `Report` |
| `report.py` | Render terminal, Markdown and JSON reports |
| `cli.py` | Command-line arguments and user-facing output |

The supported library entry point is `firstrun.run_check(CheckOptions(...))`. The CLI is a
thin wrapper around the same checker. Keep terminal concerns in `cli.py` and report
rendering in `report.py`.

## Common changes

### Add a diagnosis rule

1. Add a function to `diagnose.py` that takes a `DiagnosisContext` and returns a `Diagnosis`
   or `None`, with a docstring saying what it detects.
2. Add it to `RULES`.
3. In `tests/test_diagnose.py`, cover a realistic error and a near-miss that must not match.

Use `readme_fix=None` when the machine is the problem and the README is already accurate.

### Update the command classifier

Edit the rule tables near the top of `classifier.py`. If a tool has risky subcommands, add a
check in `_tool_specific_problem`. Cover each new rule in `tests/test_classifier.py`. If a
change allows a command that used to be blocked, include a test showing what remains blocked.

## Ground rules

- Keep execution inside the temporary workspace unless the user explicitly opts into unsafe
  commands.
- The classifier is an accident-prevention guardrail, not a security sandbox. Be conservative
  when changing it.
- Keep test fixtures offline and fast.
- Add tests for behaviour changes, and update `CHANGELOG.md` for anything users will notice.
- Comments should explain *why* a decision exists, not restate the code.
- Documentation counts as code: keep the README accurate, and check that its commands still
  work.

## Pull requests

1. Create a branch from `main`.
2. Make a focused change, with tests.
3. Run the checks above.
4. Open a pull request that explains what changed, why, and which checks you ran.

## Releasing

*For maintainers.* Releases are published to PyPI by `.github/workflows/publish.yml` when a
`v*` tag is pushed. PyPI never accepts the same version twice, so go through every step.

1. Choose the next version: a patch bump (`0.1.2` to `0.1.3`) for fixes, a minor bump
   (`0.1.x` to `0.2.0`) for new features.
2. Set `__version__` in `src/firstrun/__init__.py`. It is the only place the version lives.
3. Move the `Unreleased` entries in `CHANGELOG.md` under a new dated heading and update the
   compare links at the bottom.
4. Update the version shown to users: the GitHub Action example in `README.md` and the
   placeholder in `.github/ISSUE_TEMPLATE/bug_report.yml`.
5. Run the checks above and merge to `main`.
6. Tag and push: `git tag v0.1.3 && git push origin v0.1.3`. The workflow stops if the tag
   and `__version__` disagree.

The project page on PyPI shows the README as it was at release time, so documentation fixes
only appear there with the next release.
