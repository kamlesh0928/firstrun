# Security policy

## Supported versions

Only the latest released version receives security fixes. Please update to the latest version before reporting an issue when possible.

## Scope

firstrun runs shell commands taken from a README, so the most relevant reports are those where it does something the documentation says it will not do. Examples:

- running a command that the classifier should have skipped, without `--unsafe`;
- passing environment variables to a step that were not requested with `--pass-env`;
- reading or writing outside the temporary workspace without being asked.

Running a repository's own scripts is the whole point of the tool, and the classifier is a guardrail against accidents rather than a security boundary (see **Safety** in the README). Use `--docker` for repositories you do not trust. Findings about that documented limitation are still welcome as ordinary issues.

## Reporting a vulnerability

Please do not report security vulnerabilities in public issues. Use GitHub's **Report a vulnerability** feature in the repository's Security tab when it is enabled. If private vulnerability reporting is unavailable, contact the repository owner privately through GitHub.

Include the affected version, a minimal reproduction, and the impact. Do not include credentials or private project data.
