# Changelog

All notable changes are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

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
