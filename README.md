# firstrun

[![CI](https://github.com/kamlesh0928/firstrun/actions/workflows/ci.yml/badge.svg)](https://github.com/kamlesh0928/firstrun/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/firstrun?label=PyPI&color=blue&cacheSeconds=300)](https://pypi.org/project/firstrun/)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-blue)](https://www.python.org/downloads/)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

**Check that your README's setup instructions actually work on a fresh checkout.**

You have cloned a repository, followed its README, and hit an error on step 3: a script was
renamed, a tool was never mentioned, an environment variable was never explained. The
maintainers did not notice, because everything works on their machine.

firstrun is a linter for onboarding docs. It reads the shell commands in a README, runs them
in a throwaway copy of the project, and tells you which steps work, which fail, and what to
change in the README to fix them.

## Quick start

```sh
pipx install firstrun
firstrun check .                     # check the README in the current directory
firstrun check https://github.com/expressjs/express
```

To try unreleased changes, run `pipx install .` from a clone of this repository. Python
projects can also use firstrun directly:

```python
from firstrun import CheckOptions, run_check

report = run_check(CheckOptions(target="./my-project"))
print(report.has_failures)
for result in report.results:
    print(result.status.value, result.step.command)
```

The library call returns structured results and does not print to the terminal. See
the [API reference](#python-api) below for options and result details.

Requires Python 3.11+ on Linux or macOS. On Windows, use WSL, or pass `--docker`
(Docker Desktop must be running).

A failing run looks like this (this is real output from `tests/fixtures/broken_repo`):

```text
┏━━━┳━━━━━━━━━━━━━━┳━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┳━━━━━━━━┳━━━━━━━━━━┓
┃ # ┃ Section      ┃ Command                                 ┃ Status ┃ Duration ┃
┡━━━╇━━━━━━━━━━━━━━╇━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━╇━━━━━━━━╇━━━━━━━━━━┩
│ 1 │ Installation │ sh scripts/install.sh                   │ FAIL   │ 2 ms     │
│ 2 │ Verification │ definitely-not-installed-tool --version │ FAIL   │ 3 ms     │
└───┴──────────────┴─────────────────────────────────────────┴────────┴──────────┘
╭─ FAIL (line 6) ──────────────────────────────────────────────────────────────────────────────────╮
│ $ sh scripts/install.sh                                                                          │
│ sh: 0: cannot open scripts/install.sh: No such file                                              │
│                                                                                                  │
│ Step is probably run from the wrong directory                                                    │
│ `scripts/install.sh` was not found here, but it exists under `backend/`.                         │
│ Fix: Add `cd backend` before this step.                                                          │
╰──────────────────────────────────────────────────────────────────────────────────────────────────╯
╭─ FAIL (line 12) ─────────────────────────────────────────────────────────────────────────────────╮
│ $ definitely-not-installed-tool --version                                                        │
│ bash: line 1: definitely-not-installed-tool: command not found                                   │
│                                                                                                  │
│ `definitely-not-installed-tool` is used but not listed as a prerequisite                         │
│ This step needs `definitely-not-installed-tool`, which is not installed here and which the       │
│ README never mentions.                                                                           │
│ Fix: Add `definitely-not-installed-tool` (with a minimum version and an install link) to the     │
│ Prerequisites section.                                                                           │
╰──────────────────────────────────────────────────────────────────────────────────────────────────╯

0 of 2 steps passed. 2 failed. 0 skipped for safety.
Time to first success: no step succeeded. Total runtime: 9 ms.

Suggested README fixes:
- Add `cd backend` before this step.
- Add `definitely-not-installed-tool` (with a minimum version and an install link) to the 
Prerequisites section.
```

The exit code is `0` when every step that ran passed, `1` if any step failed or timed out, and
`2` for usage or environment errors (README not found, clone failed, bad config). That makes it
usable as a CI gate.

## How it works

```mermaid
flowchart LR
    A[workspace<br/>clone or copy] --> B[parse<br/>README code blocks]
    B --> C[classify<br/>safe / unsafe / server]
    C --> D[run<br/>one step at a time]
    D --> E[diagnose<br/>why did it fail?]
    E --> F[report<br/>terminal, Markdown, JSON]
```

1. **Workspace.** The target is cloned (`git clone --depth 1`) or copied into a temporary
   directory. Your original directory is never touched.
2. **Parse.** Fenced shell code blocks become individual steps, each tagged with its heading
   and line number. Line continuations, here-documents and `$ ` prompts are handled.
3. **Classify.** Each command is split on `&&`, `;` and `|` and judged piece by piece. The
   most restrictive verdict wins, so `npm start; sudo rm -rf /` is unsafe, not a server.
4. **Run.** Steps run in order with a timeout, a minimal environment, a private `HOME`, and
   no stdin. `cd`, `export` and `source .venv/bin/activate` carry over to later steps, the
   way they would in a real terminal. This also holds when they are chained with other work,
   as in `python -m venv .venv && source .venv/bin/activate`.
5. **Diagnose.** Failures are matched against rules that look at the error output and the
   repository's files (see below).
6. **Report.** A table, the failures with fixes, and a ready-to-paste list of README changes.

### What it diagnoses

| Symptom | Example finding |
|---|---|
| Tool not installed | `pnpm` is used but not listed as a prerequisite |
| Tool the project installs itself | `pytest` is declared in `pyproject.toml`, but the install did not reach this step |
| Missing environment variable | README never says to run `cp .env.example .env` |
| Wrong runtime version | Requires Node 20, found Node 18 (from `.nvmrc`, `engines`, `requires-python`, `go.mod`) |
| Undefined script or target | `npm run build` does not exist. Did you mean `build:prod`? |
| Wrong directory | `scripts/setup.sh` exists under `backend/`. Add `cd backend` |
| Steps in the wrong order | `npm start` runs before any install step |
| Port in use | Port 3000 is already taken |
| Missing system library | needs `libpq-dev` (apt) / `libpq` (brew) |
| Dependency conflict | `ERESOLVE`, `No matching distribution found` |
| Untrusted TLS certificate | your proxy re-signs HTTPS. This is the network, not the README |

Diagnosis is deterministic pattern matching. There is no network access and no language model.

## Safety

**firstrun executes commands taken from a README. Read this section before pointing it at
code you do not trust.**

- By default, commands that need `sudo`, delete files, install packages globally, pipe a
  download into a shell, or touch paths outside the project are **skipped and reported**, not run.
- Child processes get a minimal environment: your tokens, cloud credentials and other
  variables are not passed on, and `HOME` points at an empty private directory. CA-bundle
  variables (such as `NODE_EXTRA_CA_CERTS`) are passed so proxied networks work. Use
  `--pass-env NAME` to pass anything else.
- `pip install` is only allowed once a virtualenv has been activated (or under `--docker`).
- **The classifier is a guardrail against accidents, not a security boundary, and a
  temporary directory is not a sandbox.** A repository you do not trust can hide anything
  in its own scripts (`sh install.sh` is allowed because running the project's scripts is the
  whole point). **For untrusted repositories, use `--docker`.**
- `--unsafe` runs the skipped steps after listing them and asking you to type `yes`
  (or pass `--yes`).
- firstrun sends no data anywhere and has no telemetry.

## Options

```text
firstrun check TARGET [options]

--docker                    Run steps in a container (image picked from the project's files)
--timeout N                 Seconds per step (default 120)
--long-running-timeout N    Seconds a server must stay up to count as PASS (default 15)
--section TEXT              Only run commands under headings containing TEXT
--report PATH               Write a report; .md or .json by extension
--unsafe / --yes            Also run unsafe steps / skip the confirmation prompt
--pass-env NAME             Pass a host environment variable to steps (repeatable)
--keep-workdir              Keep the temporary workspace and print its path
--config PATH               Config file (default: firstrun.toml in the target)
--no-color                  Plain output (the NO_COLOR variable is also respected)
--debug                     Show tracebacks for unexpected errors
```

### Configuration

`firstrun.toml` in the repository (or `--config`). Command-line flags override it, and a
per-step timeout is the most specific setting of all.

```toml
[firstrun]
timeout = 180                              # seconds per step
long_running_timeout = 20                  # how long a server must stay up
skip = ["npm run deploy", "make release"]  # exact or partial matches
sections = ["Installation", "Getting started"]
pass_env = ["NPM_CONFIG_REGISTRY"]         # host variables to pass through

[firstrun.env]                             # extra variables for every step
DATABASE_URL = "sqlite:///test.db"

[firstrun.steps."npm start"]               # settings for one command
timeout = 30
```

Unknown keys and wrong types are rejected with a clear message.

### Status values

`PASS`, `FAIL`, `TIMEOUT`, `SKIPPED (unsafe)`, `SKIPPED (placeholder)`, `SKIPPED (config)`,
`SKIPPED (checkout)` and `NOT RUN`. The same words are used in the terminal, Markdown and
JSON reports. The JSON schema carries a `schema_version` field.

A few behaviours worth knowing:

- Servers count as `PASS` if they stay alive for `--long-running-timeout`, or if a step that
  hits its time limit has printed a startup message such as "listening on port 3000".
- `git clone` steps are skipped, because firstrun already has the checkout. The `cd` that
  follows them is understood.
- Commands containing placeholders (`<your-token>`, `YOUR_API_KEY`) are skipped.
- If a skipped step changes directory, the rest of its section is `NOT RUN`, because running
  it from the wrong place would only produce misleading results.

## Use it in CI

```yaml
# .github/workflows/readme.yml
name: README
on: [push, pull_request]
jobs:
  firstrun:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: kamlesh0928/firstrun@v0.1.2
        with:
          section: Installation   # optional
```

The report is added to the workflow run's summary page, whether the check passes or not.

## Limitations

- Markdown READMEs only. `README.rst` is detected, but its code blocks usually are not.
- Linux and macOS. On Windows use WSL, or `--docker`.
- Diagnosis is heuristic. It covers common failures and will miss unusual ones. Treat a
  suggestion as a lead, not a verdict.
- Commands are classified by their text. Code hidden inside a quoted `python -c "..."`
  string is not inspected.
- `--docker` mode builds its command line and cleans up its containers, but is covered by
  unit tests rather than tests against a live Docker daemon.

## Results on real projects

| Project | Result | Notes |
|---|---|---|
| expressjs/express | all runnable steps pass | skips the global `express-generator` install and the `/tmp` demo app |
| kamlesh0928/firstrun | all runnable steps pass | firstrun checking itself exposed a bug in how chained `venv && activate` steps were tracked, fixed in 0.1.2 |

## Development

See [CONTRIBUTING.md](CONTRIBUTING.md). In short:

```sh
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
pytest && ruff check . && ruff format --check . && mypy
```

firstrun checks its own README too: run `firstrun check .` from a clone. The repository's
`firstrun.toml` skips the Quick start commands, which would only install and run firstrun
itself.

## Python API

`run_check()` accepts a `CheckOptions` object and returns a `Report`. The same
types are available from the top-level `firstrun` package. `Report.to_dict()` gives
you a JSON-ready representation with a `schema_version` field.

```python
from firstrun import CheckOptions, run_check

report = run_check(
    CheckOptions(
        target="https://github.com/pallets/flask",
        section="Installation",  # optional heading filter
        timeout=90,  # seconds per command
    )
)

data = report.to_dict()
if report.has_failures:
    print(report.suggested_fixes())
```

The library does not prompt. Unsafe README commands are skipped unless
`allow_unsafe=True`; if enabled, pass a `confirm_unsafe` callback to `run_check()`.
This tool runs commands from the target project, so review projects you do not
trust and use Docker isolation where appropriate. See [Safety](#safety).

## License

MIT
