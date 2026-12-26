# firstrun

[![CI](https://github.com/kamlesh0928/firstrun/actions/workflows/ci.yml/badge.svg)](https://github.com/kamlesh0928/firstrun/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/firstrun?label=PyPI&color=blue&cacheSeconds=300)](https://pypi.org/project/firstrun/)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-blue)](https://www.python.org/downloads/)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](https://github.com/kamlesh0928/firstrun/blob/main/LICENSE)

**Check that a project's setup instructions actually work on a fresh checkout.**

You have cloned a repository, followed its README, and hit an error on step 3: a script was
renamed, a tool was never mentioned, an environment variable was never explained. The
maintainers did not notice, because everything works on their machine.

firstrun is a linter for onboarding docs. It reads the shell commands in a README, runs them
in a throwaway copy of the project, and tells you which steps work, which fail, and what to
change in the README to fix them.

## Who is it for

| You are...                             | Use firstrun to...                                                                                                                  |
| -------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------- |
| A **maintainer**                       | Find out whether a newcomer can really get your project running, and keep it that way by adding the [GitHub Action](#use-it-in-ci). |
| A **contributor** evaluating a project | See in minutes whether the setup works, before you invest an evening in it.                                                         |
| A **team lead**                        | Check the onboarding docs of internal repositories without asking a new hire to be the test.                                        |

## Installation

firstrun needs **Python 3.11 or newer**.

```sh
pip install firstrun
firstrun --version
```

To upgrade later, run `pip install --upgrade firstrun`.

If your system refuses with `externally-managed-environment` (common with Homebrew and
Debian/Ubuntu Python), install it inside a virtual environment instead, or use
[pipx](https://pipx.pypa.io/), which does that for you:

```sh
python3 -m venv .venv && source .venv/bin/activate
pip install firstrun
```

If your terminal says `firstrun` is not recognised, `python -m firstrun` runs the same program.

**On Windows**, install [Docker Desktop](https://docs.docker.com/get-docker/) and start it:
firstrun runs README commands in a POSIX shell, and `--docker` provides one. Native Windows
is not supported without it. WSL also works and needs no Docker.

## Your first check

1. **Pick a project.** Any repository whose README has setup commands in code blocks.
2. **Run firstrun on it.** Use the command for your situation:

   | Situation                                  | Command                            |
   | ------------------------------------------ | ---------------------------------- |
   | Windows                                    | `firstrun check <target> --docker` |
   | Linux, macOS or WSL, project you trust     | `firstrun check <target>`          |
   | Any system, project you do not fully trust | `firstrun check <target> --docker` |

   `<target>` is a local folder or a Git URL:

   ```sh
   firstrun check .                                          # the README in this folder
   firstrun check https://github.com/expressjs/express       # a public repository
   firstrun check https://github.com/expressjs/express --docker
   ```

   On Windows, in PowerShell:

   ```powershell
   firstrun check https://github.com/expressjs/express --docker
   ```

3. **Read the report** (see [below](#reading-the-report)). Each README command is a row
   marked `PASS`, `FAIL`, or skipped.
4. **Act on it.** Maintainers: apply the _Suggested README fixes_ and run it again.
   Contributors: the explanation under each failure tells you what is missing on your side
   or what to report upstream.

Your original directory is never touched. firstrun works on a temporary copy and deletes it
afterwards (keep it with `--keep-workdir`). The first `--docker` run downloads a base image,
which can take a few minutes. Later runs reuse it.

## Reading the report

A failing run looks like this (real output from `tests/fixtures/broken_repo`):

```text
┏━━━┳━━━━━━━━━━━━━━┳━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┳━━━━━━━━┳━━━━━━━━━━┓
┃ # ┃ Section      ┃ Command                                 ┃ Status ┃ Duration ┃
┡━━━╇━━━━━━━━━━━━━━╇━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━╇━━━━━━━━╇━━━━━━━━━━┩
│ 1 │ Installation │ sh scripts/install.sh                   │ FAIL   │ 4 ms     │
│ 2 │ Verification │ definitely-not-installed-tool --version │ FAIL   │ 2 ms     │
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
Time to first success: no step succeeded. Total runtime: 12 ms.

Suggested README fixes:
- Add `cd backend` before this step.
- Add `definitely-not-installed-tool` (with a minimum version and an install link) to the
Prerequisites section.
```

- **The table** has one row per command, with the README heading it appeared under.
- **Each failure** shows the command, its output, the likely cause, and a concrete `Fix:`
  for the README.
- **Time to first success** is how long it took for the first real setup step to pass.
  It is a rough measure of how welcoming the README is.
- **Suggested README fixes** is a ready-to-paste summary of every change worth making.

The exit code makes firstrun usable as a CI gate:

|  Code | Meaning                                                                   |
| ----: | ------------------------------------------------------------------------- |
|   `0` | Every step that ran passed                                                |
|   `1` | At least one step failed or timed out                                     |
|   `2` | Usage or environment problem (README not found, clone failed, bad config) |
| `130` | Interrupted with Ctrl+C                                                   |

Add `--report report.md` (or `report.json`) to save the result as a file.

## How it works

| Stage            | What happens                                                                                                                                                                                                                                                                                 |
| ---------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **1. Workspace** | The target is cloned (`git clone --depth 1`) or copied into a temporary directory.                                                                                                                                                                                                           |
| **2. Parse**     | Fenced shell code blocks become individual steps, each tagged with its heading and line number. Line continuations, here-documents and `$ ` prompts are handled.                                                                                                                             |
| **3. Classify**  | Each command is split on `&&`, `;` and `\|` and judged piece by piece. The most restrictive verdict wins, so `npm start; sudo rm -rf /` is unsafe, not a server.                                                                                                                             |
| **4. Run**       | Steps run in order with a timeout, a minimal environment, a private `HOME`, and no stdin. `cd`, `export` and `source .venv/bin/activate` carry over to later steps, the way they would in a real terminal, including when chained as in `python -m venv .venv && source .venv/bin/activate`. |
| **5. Diagnose**  | Failures are matched against rules that look at the error output and the repository's files.                                                                                                                                                                                                 |
| **6. Report**    | A table, the failures with fixes, and a list of README changes.                                                                                                                                                                                                                              |

### What it diagnoses

| Symptom                          | Example finding                                                                         |
| -------------------------------- | --------------------------------------------------------------------------------------- |
| Tool not installed               | `pnpm` is used but not listed as a prerequisite                                         |
| Tool the project installs itself | `pytest` is declared in `pyproject.toml`, but the install did not reach this step       |
| Missing environment variable     | README never says to run `cp .env.example .env`                                         |
| Wrong runtime version            | Requires Node 20, found Node 18 (from `.nvmrc`, `engines`, `requires-python`, `go.mod`) |
| Undefined script or target       | `npm run build` does not exist. Did you mean `build:prod`?                              |
| Wrong directory                  | `scripts/setup.sh` exists under `backend/`. Add `cd backend`                            |
| Steps in the wrong order         | `npm start` runs before any install step                                                |
| Port in use                      | Port 3000 is already taken                                                              |
| Missing system library           | needs `libpq-dev` (apt) / `libpq` (brew)                                                |
| Dependency conflict              | `ERESOLVE`, `No matching distribution found`                                            |
| Untrusted TLS certificate        | your proxy re-signs HTTPS. This is the network, not the README                          |

Diagnosis is deterministic pattern matching. There is no network access and no language model.

## Running in Docker

`--docker` runs every step inside a container instead of on your machine. Only the temporary
copy of the project is mounted, so nothing outside it can be changed. Use it on Windows, and
whenever you are checking code you do not trust.

firstrun picks the image from the project's files:

| The project has                                               | Image                                                                                       |
| ------------------------------------------------------------- | ------------------------------------------------------------------------------------------- |
| `package.json`                                                | `node:<major>` from `.nvmrc` or `engines`, otherwise `node:20`                              |
| `pyproject.toml`, `requirements.txt`, `setup.py` or `Pipfile` | `python:<major.minor>` from `.python-version` or `requires-python`, otherwise `python:3.11` |
| `go.mod`                                                      | `golang:<major.minor>` from `go.mod`, otherwise `golang:1.22`                               |
| `Cargo.toml`                                                  | `rust:1`                                                                                    |
| none of the above                                             | `ubuntu:24.04`, a minimal image, so tools the README expects may be missing                 |

Because every step is its own container, firstrun carries your `cd`, `export` and virtual
environment activation into each one. A `pip install` is allowed under `--docker` because it
cannot reach your system Python. Commands that need elevated privileges or a system package
manager (`sudo`, `apt`) are still skipped unless you pass `--unsafe`.

## Command reference

```text
firstrun check TARGET [options]
```

| Option                     | Description                                                                          |
| -------------------------- | ------------------------------------------------------------------------------------ |
| `--docker`                 | Run steps in a container (image picked from the project's files)                     |
| `--timeout N`              | Seconds allowed per step (default 120)                                               |
| `--long-running-timeout N` | Seconds a server must stay up to count as PASS (default 15)                          |
| `--include-optional`       | Also run steps under headings marked "(optional)" (skipped by default)               |
| `--section TEXT`           | Only run commands under headings containing TEXT                                     |
| `--report PATH`            | Write a report; `.md` or `.json` by extension                                        |
| `--unsafe`                 | Also run steps classified as unsafe, after listing them and asking you to type `yes` |
| `--yes`                    | Skip that confirmation prompt                                                        |
| `--pass-env NAME`          | Pass a host environment variable to steps (repeatable)                               |
| `--keep-workdir`           | Keep the temporary workspace and print its path                                      |
| `--config PATH`            | Config file (default: `firstrun.toml` in the target)                                 |
| `--no-color`               | Plain output (the `NO_COLOR` variable is also respected)                             |
| `--debug`                  | Show tracebacks for unexpected errors                                                |
| `--version`                | Show the version and exit                                                            |

### Configuration

Put a `firstrun.toml` in the repository (or pass `--config`). Command-line flags override it,
and a per-step timeout is the most specific setting of all.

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

The same words appear in the terminal, Markdown and JSON reports. The JSON schema carries a
`schema_version` field.

| Status                        | Meaning                                                                                                                    |
| ----------------------------- | -------------------------------------------------------------------------------------------------------------------------- |
| `PASS`                        | The command succeeded                                                                                                      |
| `FAIL`                        | The command exited with an error                                                                                           |
| `TIMEOUT`                     | Still running at its time limit and did not look like a server. Inconclusive: rerun with a larger `--timeout`              |
| `SKIPPED (unsafe)`            | Classified as risky, so it was not run. Pass `--unsafe` to run it                                                          |
| `SKIPPED (placeholder)`       | Contains text the reader must replace, such as `<your-token>` or `YOUR_API_KEY`                                            |
| `SKIPPED (config)`            | Listed under `skip` in `firstrun.toml`                                                                                     |
| `SKIPPED (checkout)`          | A `git clone` of the project itself. firstrun already has the checkout                                                     |
| `SKIPPED (optional)`          | Under a heading that says "optional". Pass `--include-optional` to run it                                                  |
| `SKIPPED (file in README)`    | Needs a file that the README only shows in a code block, such as a `main.go` listing                                       |
| `SKIPPED (docker)`            | A `docker` command or image build under `--docker`, which cannot run inside the container                                  |
| `SKIPPED (published package)` | Installs the released copy of the project itself (`npm install axios` inside axios), which says nothing about the checkout |
| `NOT RUN`                     | An earlier step in the section failed, or changed directory and was skipped                                                |

A few behaviours worth knowing:

- A server counts as `PASS` if it stays alive for `--long-running-timeout`, or if a step that
  hits its time limit has printed a startup message such as "listening on port 3000".
- The `cd` that follows a skipped `git clone` is understood.
- If a skipped step changes directory, the rest of its section is `NOT RUN`, because running
  it from the wrong place would only produce misleading results.

## Safety

**firstrun executes commands taken from a README. Read this section before pointing it at
code you do not trust.**

- By default, commands that need `sudo`, delete files, install packages globally, pipe a
  download into a shell, or touch paths outside the project are **skipped and reported**, not run.
- Child processes get a minimal environment: your tokens, cloud credentials and other
  variables are not passed on, and `HOME` points at an empty private directory. CA-bundle
  variables (such as `NODE_EXTRA_CA_CERTS`) are passed so proxied networks work. Use
  `--pass-env NAME` to pass anything else.
- `pip install` is only allowed once a virtual environment has been activated (or under `--docker`).
- **The classifier is a guardrail against accidents, not a security boundary, and a
  temporary directory is not a sandbox.** A repository you do not trust can hide anything
  in its own scripts (`sh install.sh` is allowed because running the project's scripts is the
  whole point). **For untrusted repositories, use `--docker`.**
- firstrun sends no data anywhere and has no telemetry.

## Troubleshooting

| What you see                                               | Why, and what to do                                                                                                                                                                               |
| ---------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `native Windows is not supported yet`                      | Add `--docker` (Docker Desktop must be running), or use WSL.                                                                                                                                      |
| `--docker was given, but the docker command was not found` | Install Docker Desktop and start it. Check that `docker --version` works in the same terminal, then retry.                                                                                        |
| Every step fails with a message about the Docker daemon    | Docker is installed but not running. Start Docker Desktop and retry.                                                                                                                              |
| `firstrun` is not recognised                               | Run `python -m firstrun check ...` instead, or add Python's scripts folder to your `PATH`.                                                                                                        |
| `externally-managed-environment` during install            | Install into a virtual environment or with pipx (see [Installation](#installation)).                                                                                                              |
| A step shows `SKIPPED (unsafe)`                            | Expected. The reason is in the report. Use `--docker` to allow `pip install`, or `--unsafe` to run it anyway.                                                                                     |
| `Could not clone ...`                                      | Check the URL and that the repository is public. firstrun never prompts for credentials, so for a private repository clone it yourself and check the folder.                                      |
| `No README.md, README.rst, or README found`                | Run it from the folder that holds the README, or pass that folder as the target.                                                                                                                  |
| A step ends in `TIMEOUT`                                   | Raise `--timeout`. The first `--docker` run is slower because it downloads an image.                                                                                                              |
| An HTTPS certificate error                                 | Usually a corporate proxy re-signing traffic. This is the network, not the README. Make your CA-bundle variables available with `--pass-env`.                                                     |
| A tool you have installed is "not found"                   | Steps get a minimal environment. Natively only `PATH` is inherited, and under `--docker` only what the image provides exists. A real finding: the README should list that tool as a prerequisite. |

Still stuck? [Open an issue](https://github.com/kamlesh0928/firstrun/issues) with the command
you ran, the output, and the output of `firstrun --version`.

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
      - uses: kamlesh0928/firstrun@v0.1.3
        with:
          section: Installation # optional
```

The report is added to the workflow run's summary page, whether the check passes or not.
Inputs: `path` (default `.`), `timeout` (default `120`), `section`, and `docker` (`"true"` or
`"false"`).

## Python API

`run_check()` accepts a `CheckOptions` object and returns a `Report`. The library call returns
structured results and does not print to the terminal. `Report.to_dict()` gives a JSON-ready
representation with a `schema_version` field.

```python
from firstrun import CheckOptions, run_check

report = run_check(
    CheckOptions(
        target="https://github.com/pallets/flask",
        section="Installation",  # optional heading filter
        timeout=90,  # seconds per command
    )
)

for result in report.results:
    print(result.status.value, result.step.command)

if report.has_failures:
    print(report.suggested_fixes())
data = report.to_dict()
```

The library never prompts. Unsafe README commands are skipped unless `allow_unsafe=True`; if
you enable it, also pass a `confirm_unsafe` callback to `run_check()`. Set `docker=True` to
run steps in containers. The same types are available from the top-level `firstrun` package.
This tool runs commands from the target project, so review projects you do not trust and use
Docker isolation where appropriate (see [Safety](#safety)).

## Limitations

- Markdown READMEs only. `README.rst` is detected, but its code blocks usually are not.
- Linux and macOS natively. On Windows use WSL, or `--docker`.
- Diagnosis is heuristic. It covers common failures and will miss unusual ones. Treat a
  suggestion as a lead, not a verdict.
- Commands are classified by their text. Code hidden inside a quoted `python -c "..."`
  string is not inspected.
- `--docker` uses one image per project, chosen from the table above. A project that needs
  two runtimes (for example Node and Python) gets only the first match.
- `--docker` starts a fresh container for every step. Changes outside the repository folder
  (a `rustup target add`, system packages, global installs) do not carry over to later steps.
- `--docker` mode builds its command line and cleans up its containers, but is covered by
  unit tests rather than tests against a live Docker daemon.

## Results on real projects

| Project              | Result                  | Notes                                                                                                       |
| -------------------- | ----------------------- | ----------------------------------------------------------------------------------------------------------- |
| expressjs/express    | all runnable steps pass | skips the global `express-generator` install and the `/tmp` demo app                                        |
| kamlesh0928/firstrun | all runnable steps pass | firstrun checking itself exposed a bug in how chained `venv && activate` steps were tracked, fixed in 0.1.2 |

Have you checked a project? Share what you found in a
[GitHub issue](https://github.com/kamlesh0928/firstrun/issues).

## Development

See [CONTRIBUTING.md](https://github.com/kamlesh0928/firstrun/blob/main/CONTRIBUTING.md) for the
full guide. In short:

```sh
git clone https://github.com/kamlesh0928/firstrun.git
cd firstrun
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
pytest && ruff check . && ruff format --check . && mypy
```

firstrun checks its own README too: run `firstrun check .` from a clone. The repository's
`firstrun.toml` skips the commands that install and run firstrun itself.

## License

[MIT](https://github.com/kamlesh0928/firstrun/blob/main/LICENSE)
