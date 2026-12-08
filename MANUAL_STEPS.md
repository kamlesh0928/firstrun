# Owner setup and first release

This checklist covers steps that need your accounts, repository settings, or release decision. The package, docs, tests, and GitHub workflows belong in the project; this file is only a personal launch checklist and can be removed after the first release.

## 1. Review the project locally

From the repository root, use Python 3.11 or newer and run:

```sh
python -m venv .venv
# Linux/macOS/WSL:
source .venv/bin/activate
# Windows PowerShell instead:
# .venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]"
pytest
ruff check .
ruff format --check .
mypy
mypy --platform win32
```

The runtime executes README commands in a temporary working copy. Read the [Safety section](README.md#safety) before trying it on repositories you do not trust.

## 2. Choose the public names and links

Check whether `firstrun` is available on [PyPI](https://pypi.org/project/firstrun/) and whether the GitHub repository name is available. If the distribution name is taken, update `[project].name` in `pyproject.toml` and the documented install commands. The Python import name (`firstrun`) and CLI command (`firstrun`) can stay the same.

Once you know your GitHub username or organization, add the repository URL to `pyproject.toml` project URLs and add the CI badge to `README.md`. Do not publish placeholder URLs.

## 3. Create and push the GitHub repository

Create a **public** empty repository named `firstrun` on GitHub. Then, from this project folder:

```sh
git add .
git status                 # confirm no credentials, virtualenvs, or build output are staged
git commit -m "Prepare firstrun for its first release"
git branch -M main
git remote add origin https://github.com/YOUR_ACCOUNT/firstrun.git
git push -u origin main
```

If a remote already exists, inspect it with `git remote -v` and update it as needed instead of adding a second `origin`.

## 4. Check GitHub Actions and repository settings

Open the repository's **Actions** tab and confirm the CI, package build, and self-check workflows pass. Enable Actions if GitHub asks. Add a description and topics to the repository settings, and make sure the default branch is `main`.

For community maintenance, review the issue and pull request templates under `.github/` and update the security contact in `SECURITY.md` to an address you monitor.

## 5. Set up PyPI publishing

Create and verify a PyPI account, enable two-factor authentication, and claim the package name by publishing the first release. Prefer PyPI **Trusted Publishing** connected to the GitHub repository and release workflow, so no long-lived token is stored in GitHub. If you choose token publishing instead, add the token as a GitHub Actions secret and never commit it.

Before the first upload, inspect `pyproject.toml`, `README.md`, `LICENSE`, and the built distribution contents. Confirm the project name, version, package description, Python requirement, license, and repository links are correct.

## 6. Build and inspect the release locally

```sh
python -m pip install build twine
python -m build
twine check dist/*
```

For a first upload rehearsal, configure a TestPyPI account and upload there first. TestPyPI is separate from PyPI and requires its own account and credentials.

## 7. Publish and verify

After choosing the release version, update `__version__` in `src/firstrun/__init__.py` and the matching entry in `CHANGELOG.md`. Commit the release, create a matching version tag (for example `v0.1.0`), and push the commit and tag. Publish the built artifacts to PyPI using Trusted Publishing or your chosen protected token workflow.

Then install the published package in a clean environment and check the command and import:

```sh
python -m venv /tmp/firstrun-check
# Activate that environment, then:
python -m pip install firstrun
firstrun --version
python -c "from firstrun import CheckOptions, run_check; print(CheckOptions, run_check)"
```

Create a GitHub Release for the tag and include the relevant changelog notes. Confirm the PyPI project page links to the public repository and that the wheel and source distribution are available.

## 8. Keep the project healthy

- Respond to issues and review pull requests; label good first contributions when they are genuinely approachable.
- Keep compatibility, safety, and public API changes documented in the changelog.
- For each release, update the version, run the checks, build the distributions, tag the commit, publish, and verify a clean install.
- Remove this file after launch if you no longer need its account-specific checklist.
