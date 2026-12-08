# Your manual steps

Everything below needs your accounts, your machine, or a real network, so it cannot be done
for you. Do them in order.

> **Windows users:** firstrun runs commands with a POSIX shell and does not work natively on
> Windows. Install [WSL 2](https://learn.microsoft.com/windows/wsl/install) (Ubuntu), open an
> Ubuntu terminal, and run **every command in this file from there**, with the project
> inside the Linux filesystem (for example `~/firstrun`), not under `/mnt/c`.

## 1. Set up the environment

```sh
python3 --version          # must be 3.11 or newer
cd firstrun                # the folder containing pyproject.toml
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
```

Expected: the install finishes without errors, and `firstrun --version` prints `firstrun 0.1.0`.

## 2. Run the checks

```sh
pytest
ruff check .
ruff format --check .
mypy
```

Expected: about 400 tests pass in roughly 10 to 15 seconds, and the other three report no
issues. A few tests are skipped on native Windows; that is normal.

## 3. Try it yourself

On the bundled fixtures first:

```sh
firstrun check tests/fixtures/good_repo        # exit code 0
firstrun check tests/fixtures/broken_repo      # exit code 1, suggests "cd backend"
firstrun check tests/fixtures/unsafe_repo      # exit code 0, five steps skipped
echo $?                                        # shows the exit code of the last run
```

Then on real projects (the first run may take a minute; npm and pip downloads count):

```sh
firstrun check https://github.com/expressjs/express
firstrun check https://github.com/pallets/flask
firstrun check https://github.com/fastapi/fastapi --report fastapi.md
```

Expect many `SKIPPED (unsafe)` lines. That is the safety classifier working, for example on
global installs. For code you do not trust, add `--docker` (needs Docker installed).

## 4. Check that the name is free

```sh
pip index versions firstrun        # "No matching distribution" means the name is free on PyPI
```

Also search <https://github.com/search?q=firstrun&type=repositories> and
<https://pypi.org/project/firstrun/>. If the PyPI name is taken, change **only** the
distribution name in `pyproject.toml`:

```toml
[project]
name = "firstrun-cli"
```

The command stays `firstrun` (set by `[project.scripts]`) and the import package stays
`firstrun`, so no code changes are needed. Update the install line in the README to match.

## 5. Create the GitHub repository

Replace `YOUR_USERNAME`. With the [GitHub CLI](https://cli.github.com/):

```sh
git init -b main
git add .
git status                 # check: no .venv, __pycache__ or .ruff_cache listed
git commit -m "Initial commit"
gh repo create YOUR_USERNAME/firstrun --public --source=. --push
```

Without the CLI, create an empty repository on github.com, then:

```sh
git remote add origin https://github.com/YOUR_USERNAME/firstrun.git
git push -u origin main
```

## 6. Make sure CI passes

Open the **Actions** tab of your repository (enable workflows if GitHub asks). The `test`
(three Python versions), `package` and `self-check` jobs should all go green.

Add this line below the title in `README.md`, then commit and push:

```markdown
[![CI](https://github.com/YOUR_USERNAME/firstrun/actions/workflows/ci.yml/badge.svg)](https://github.com/YOUR_USERNAME/firstrun/actions/workflows/ci.yml)
```

If a job fails, open it and read the first red line. Do not guess; paste the log into Codex
and ask for a fix.

## 7. Test the GitHub Action from another repository

Create a small second repository with a README containing a few shell commands, add
`.github/workflows/readme.yml` from the README's "Use it in CI" section, replace
`YOUR_USERNAME/firstrun@v0.1.0` with `YOUR_USERNAME/firstrun@main` (you have not tagged a
release yet), push, and open the workflow run. The report appears on the run's summary page.

## 8. Record a short demo

Keep it to about 20 seconds: run `firstrun check` on a repo whose README has a real problem.

```sh
pip install asciinema            # or: brew install asciinema
asciinema rec demo.cast          # run your command, then press Ctrl+D
# Convert to a GIF with agg (https://github.com/asciinema/agg, install per its README):
agg demo.cast demo.gif
# Alternative: https://github.com/charmbracelet/vhs records from a script and writes a GIF.
```

Put `demo.gif` in the repository and add `![demo](demo.gif)` under the README's first
paragraph.

## 9. Run it on real projects and record what you find

This is the most persuasive part of your submission. Run firstrun on 5 to 10 popular open
source projects (try ones with long READMEs and a mix of languages). For each one, note:
which steps failed, whether the diagnosis was **correct**, and whether the README really has
a problem. Fill in the "Results on real projects" table in `README.md`.

Be honest about misses. If a diagnosis was wrong or a step was skipped that should have run,
open an issue in your own repository describing it. Judges trust a candid "known limitations"
list more than a perfect-looking one. If you open a pull request to fix a real README
problem you found, mention it in your submission.

## 10. Optional: publish to PyPI

1. Create an account at <https://pypi.org/account/register/> and enable two-factor authentication.
2. Create an API token under Account settings, scoped to the project once it exists.
3. Build and upload:

```sh
pip install build twine
python -m build
twine check dist/*
twine upload dist/*             # username: __token__   password: your token
```

Test it in a clean environment: `pipx install firstrun && firstrun --version`. Optionally try
<https://test.pypi.org> first with `twine upload --repository testpypi dist/*`.

## 11. Tag the release

```sh
# In CHANGELOG.md, change "0.1.0 - Unreleased" to today's date and commit.
git tag v0.1.0
git push origin v0.1.0
gh release create v0.1.0 --title "v0.1.0" --notes-file CHANGELOG.md
```

## 12. Write the SWoC submission

Copy this template and fill it in. Lead with the problem, not the technology.

```markdown
# firstrun: a linter for README setup instructions

## The problem
I have lost hours to READMEs whose setup steps no longer work: [your own example].
Maintainers rarely notice because everything works on their machine.

## What I built
firstrun reads the shell commands in a README, runs them in a throwaway copy of the
project, and reports which steps fail, why, and what to change in the README.
[Add one screenshot or the demo GIF.]

## Results
I ran it on [N] real projects. It found [X] genuine problems, such as [one concrete
example]. It correctly skipped [Y] unsafe steps. [One honest miss and what it taught me.]

## How Codex helped
[What you asked Codex for, what it got right, and where you had to steer it or fix its
output. Concrete examples are best: for instance, the first version treated a whole
code block as a single step, and I caught that by running it on real READMEs.]

## Try it
pipx install firstrun    (or: pipx install git+https://github.com/YOUR_USERNAME/firstrun)
firstrun check https://github.com/expressjs/express

## Links
- Repository: https://github.com/YOUR_USERNAME/firstrun
- Demo: [GIF or video]
- Release: https://github.com/YOUR_USERNAME/firstrun/releases/tag/v0.1.0
```

## Known limitations

See the "Limitations" section of the README. The main ones: `--docker` is covered by unit
tests but has not been exercised against a live Docker daemon in development; diagnosis is
heuristic; the safety classifier is a guardrail, not a sandbox.
