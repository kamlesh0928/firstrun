# Changelog

All notable changes are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

## [0.1.2] - 2026-12-15

Found by running firstrun on its own README.

### Fixed
- A virtualenv activated inside a chained step, such as
  `python -m venv .venv && source .venv/bin/activate`, was forgotten as soon as that
  step finished. Without `--docker` the next `pip install` was skipped as unsafe; with
  `--docker` it ran in a throwaway container, so later steps failed with
  `command not found`. Activation, `cd` and `export` inside `&&` and `;` chains now carry
  over to later steps once the chain has succeeded. Subshells, pipes, `||` and
  redirections are deliberately left alone, so `(cd build && make)` does not leak its `cd`.
- A command with a variable prefix, such as `PORT=3001 npm start`, was recorded as a
  variable assignment and never run, yet reported as PASS. It now runs.
- A missing tool that the project's own manifest lists (for example `pytest` under a `dev`
  extra) was reported as "not listed as a prerequisite", which sent readers to fix the
  wrong thing. It is now reported as a project dependency that was not found, and the
  README is no longer blamed when an install step already exists.

### Added
- `firstrun.toml` in this repository, so `firstrun check .` skips the Quick start commands.
- Python 3.14 in the CI matrix and package classifiers.
- A release check that refuses to publish when the Git tag and the package version differ.

### Changed
- README rewritten for newcomers: `pip install firstrun` as the main install command, a
  "Your first check" walkthrough, a table showing which command to use on Windows, Linux and
  macOS, `--docker` documented in full (images, what is allowed), and a troubleshooting table.
  It is also written to render correctly on PyPI.
- CONTRIBUTING gained Windows (PowerShell) setup and a maintainer release checklist.
- Documentation no longer refers to the PyPI release as upcoming.
- Source files use Unix line endings (enforced by `.gitattributes`), and `.gitignore`
  covers secrets, coverage output and editor files.

## [0.1.1] - 2026-12-09

### Fixed
- Docker runs README commands with Bash when it is available, falling back to POSIX shell otherwise.

## [0.1.0] - 2026-12-09

First release.

### Added
- `firstrun check <path-or-git-url>`: runs the shell commands in a README inside a throwaway
  copy of the project and reports which steps work.
- One step per command, with section headings and README line numbers.
- Command classifier that judges each part of a chained command and keeps the most
  restrictive verdict; unsafe commands are skipped with a stated reason.
- Shell state carried between steps: `cd`, `export`, and virtualenv activation.
- Rule-based diagnosis: missing tool, missing environment variable, runtime version
  mismatch, undefined script or target, wrong directory, wrong step order, port in use,
  missing system library, dependency conflict, untrusted TLS certificate.
- Static pre-checks on the README.
- Terminal, Markdown and JSON reports (`schema_version` 1); exit codes 0, 1 and 2.
- `firstrun.toml` configuration, `--pass-env`, and `--docker` execution.
- GitHub Action that publishes the report to the workflow summary.

[Unreleased]: https://github.com/kamlesh0928/firstrun/compare/v0.1.2...HEAD
[0.1.2]: https://github.com/kamlesh0928/firstrun/compare/v0.1.1...v0.1.2
[0.1.1]: https://github.com/kamlesh0928/firstrun/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/kamlesh0928/firstrun/releases/tag/v0.1.0
