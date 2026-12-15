"""End-to-end tests: real READMEs, real subprocesses, specific expectations."""

import os
import shutil
from pathlib import Path

import pytest

from firstrun.checker import CheckOptions, run_check
from firstrun.errors import ConfigError, FirstrunError
from firstrun.models import Status

from .helpers import FIXTURES, fenced

pytestmark = pytest.mark.skipif(os.name == "nt", reason="native execution is POSIX-only")


def statuses(report):
    return [result.status for result in report.results]


def make_repo(tmp_path: Path, readme: str, **files: str) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "README.md").write_text(readme)
    for name, content in files.items():
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
    return repo


class TestFixtures:
    def test_good_repo_passes_every_step(self):
        report = run_check(CheckOptions(str(FIXTURES / "good_repo")))
        assert statuses(report) == [Status.PASS] * 4
        assert not report.has_failures
        assert report.time_to_first_success is not None

    def test_cd_persists_between_steps_in_good_repo(self):
        report = run_check(CheckOptions(str(FIXTURES / "good_repo")))
        assert "hello from app" in report.results[3].stdout

    def test_broken_repo_fails_with_useful_diagnoses(self):
        report = run_check(CheckOptions(str(FIXTURES / "broken_repo")))
        assert statuses(report) == [Status.FAIL, Status.FAIL]
        first, second = report.results
        assert "cd backend" in (first.diagnoses[0].readme_fix or "")
        assert "definitely-not-installed-tool" in second.diagnoses[0].title

    def test_missing_env_repo_suggests_copying_the_template(self):
        report = run_check(CheckOptions(str(FIXTURES / "missing_env_repo")))
        assert statuses(report) == [Status.FAIL]
        assert "cp .env.example .env" in report.suggested_fixes()[0]

    def test_unsafe_repo_runs_only_the_harmless_step(self):
        marker = Path("/tmp/firstrun-unsafe-fixture-marker")
        marker.unlink(missing_ok=True)

        report = run_check(CheckOptions(str(FIXTURES / "unsafe_repo")))

        assert statuses(report) == [Status.PASS] + [Status.SKIPPED_UNSAFE] * 5
        assert not marker.exists(), "an unsafe command was executed"
        assert not report.has_failures

    def test_original_fixture_directory_is_untouched(self):
        before = sorted(p.name for p in (FIXTURES / "good_repo").rglob("*"))
        run_check(CheckOptions(str(FIXTURES / "good_repo")))
        assert sorted(p.name for p in (FIXTURES / "good_repo").rglob("*")) == before
        assert not (FIXTURES / "good_repo" / ".env").exists()


class TestStateBetweenSteps:
    def test_export_reaches_later_steps(self, tmp_path):
        repo = make_repo(
            tmp_path, "## Run\n" + fenced("sh", "export GREETING=hi", "echo $GREETING")
        )
        report = run_check(CheckOptions(str(repo)))
        assert report.results[1].stdout.strip() == "hi"

    def test_pip_install_runs_once_a_venv_has_been_activated(self, tmp_path):
        # A stand-in "venv" built by README steps, with a fake pip that proves
        # the venv's bin directory is first on PATH.
        steps = [
            "mkdir -p .v/bin",
            "touch .v/bin/activate",
            "printf '#!/bin/sh\\necho pip-from-venv\\n' > .v/bin/pip",
            "chmod +x .v/bin/pip",
            "source .v/bin/activate",
            "pip install requests",
        ]
        repo = make_repo(tmp_path, "## Setup\n" + fenced("sh", *steps))
        report = run_check(CheckOptions(str(repo)))
        assert statuses(report) == [Status.PASS] * 6
        assert "pip-from-venv" in report.results[5].stdout

    def test_pip_install_is_skipped_without_a_venv(self, tmp_path):
        repo = make_repo(tmp_path, "## Setup\n" + fenced("sh", "pip install requests"))
        assert statuses(run_check(CheckOptions(str(repo)))) == [Status.SKIPPED_UNSAFE]

    def test_venv_activated_inside_a_chained_step_reaches_later_steps(self, tmp_path):
        # Regression for `python -m venv .venv && source .venv/bin/activate`: the
        # activation happens in a shell that exits, so firstrun has to carry it over.
        # The stand-in venv keeps this test offline and fast.
        chained = "mkdir -p .v/bin && touch .v/bin/activate && source .v/bin/activate"
        steps = [chained, "pip install requests", "echo $VIRTUAL_ENV"]
        # A fake pip proves the venv's bin directory is first on PATH.
        repo = make_repo(tmp_path, "## Setup\n" + fenced("sh", *steps))
        (repo / ".v" / "bin").mkdir(parents=True)
        (repo / ".v" / "bin" / "pip").write_text("#!/bin/sh\necho pip-from-venv\n")
        (repo / ".v" / "bin" / "pip").chmod(0o755)

        report = run_check(CheckOptions(str(repo)))

        assert statuses(report) == [Status.PASS] * 3
        assert "pip-from-venv" in report.results[1].stdout
        assert report.results[2].stdout.strip().endswith(".v")

    def test_cd_inside_a_chained_step_reaches_later_steps(self, tmp_path):
        steps = ["mkdir -p backend && cd backend", "pwd"]
        repo = make_repo(tmp_path, "## Setup\n" + fenced("sh", *steps))
        report = run_check(CheckOptions(str(repo)))
        assert statuses(report) == [Status.PASS, Status.PASS]
        assert report.results[1].stdout.strip().endswith("backend")

    def test_a_failed_chain_does_not_change_later_steps(self, tmp_path):
        steps = ["cd backend && false", "pwd"]
        repo = make_repo(tmp_path, "## Setup\n" + fenced("sh", *steps), **{"backend/.keep": ""})
        report = run_check(CheckOptions(str(repo)))
        assert report.results[0].status is Status.FAIL
        assert not report.results[1].stdout.strip().endswith("backend")

    def test_a_variable_prefix_command_actually_runs(self, tmp_path):
        # Regression: `NAME=value command` used to be mistaken for a bare assignment
        # and reported as PASS without ever starting the command.
        repo = make_repo(
            tmp_path,
            "## Run\n" + fenced("sh", "GREETING=hello bash show.sh"),
            **{"show.sh": 'echo "$GREETING from the script"\n'},
        )
        report = run_check(CheckOptions(str(repo)))
        assert statuses(report) == [Status.PASS]
        assert report.results[0].stdout.strip() == "hello from the script"

    def test_git_clone_and_cd_are_skipped_and_the_rest_runs_in_the_checkout(self, tmp_path):
        readme = "## Setup\n" + fenced(
            "sh", "git clone https://example.com/acme/widget.git", "cd widget", "echo built"
        )
        report = run_check(CheckOptions(str(make_repo(tmp_path, readme))))
        assert statuses(report) == [Status.SKIPPED_CHECKOUT, Status.PASS, Status.PASS]

    def test_clone_chained_with_a_real_command_still_runs_the_command(self, tmp_path):
        readme = "## Setup\n" + fenced(
            "sh", "git clone https://example.com/a/w.git && cd w && echo ran"
        )
        report = run_check(CheckOptions(str(make_repo(tmp_path, readme))))
        assert statuses(report) == [Status.PASS]
        assert report.results[0].stdout.strip() == "ran"


class TestFailureHandling:
    def test_later_steps_in_a_failed_section_are_not_run(self, tmp_path):
        readme = (
            "## Setup\n"
            + fenced("sh", "false", "echo never")
            + "\n## Other\n"
            + fenced("sh", "echo still runs")
        )
        report = run_check(CheckOptions(str(make_repo(tmp_path, readme))))
        assert statuses(report) == [Status.FAIL, Status.NOT_RUN, Status.PASS]

    def test_version_checks_still_run_after_a_failure(self, tmp_path):
        readme = "## Setup\n" + fenced("sh", "false", "node --version")
        report = run_check(CheckOptions(str(make_repo(tmp_path, readme))))
        assert report.results[1].status is not Status.NOT_RUN

    def test_timeout_is_reported(self, tmp_path):
        readme = "## Setup\n" + fenced("sh", "sleep 5")
        report = run_check(CheckOptions(str(make_repo(tmp_path, readme)), timeout=1))
        assert statuses(report) == [Status.TIMEOUT]
        assert report.has_failures

    def test_server_that_stays_up_counts_as_pass(self, tmp_path):
        readme = "## Run\n" + fenced("sh", "python3 -m http.server 0")
        report = run_check(CheckOptions(str(make_repo(tmp_path, readme)), long_running_timeout=1))
        assert statuses(report) == [Status.PASS]
        assert "stayed alive" in report.results[0].reason


class TestSkipping:
    def test_placeholders_are_skipped(self, tmp_path):
        readme = "## Setup\n" + fenced("sh", "echo <your-token>")
        report = run_check(CheckOptions(str(make_repo(tmp_path, readme))))
        assert statuses(report) == [Status.SKIPPED_PLACEHOLDER]

    def test_config_skip_list(self, tmp_path):
        readme = "## Setup\n" + fenced("sh", "echo keep", "echo deploy now")
        repo = make_repo(tmp_path, readme, **{"firstrun.toml": '[firstrun]\nskip = ["deploy"]\n'})
        assert statuses(run_check(CheckOptions(str(repo)))) == [Status.PASS, Status.SKIPPED_CONFIG]

    def test_config_env_is_visible_to_steps(self, tmp_path):
        readme = "## Setup\n" + fenced("sh", "echo $DATABASE_URL")
        repo = make_repo(
            tmp_path, readme, **{"firstrun.toml": '[firstrun.env]\nDATABASE_URL = "sqlite://x"\n'}
        )
        assert run_check(CheckOptions(str(repo))).results[0].stdout.strip() == "sqlite://x"

    def test_config_timeout_is_honoured(self, tmp_path):
        readme = "## Setup\n" + fenced("sh", "sleep 5")
        repo = make_repo(tmp_path, readme, **{"firstrun.toml": "[firstrun]\ntimeout = 1\n"})
        assert statuses(run_check(CheckOptions(str(repo)))) == [Status.TIMEOUT]

    def test_cli_timeout_beats_config_timeout(self, tmp_path):
        readme = "## Setup\n" + fenced("sh", "sleep 2")
        repo = make_repo(tmp_path, readme, **{"firstrun.toml": "[firstrun]\ntimeout = 1\n"})
        assert statuses(run_check(CheckOptions(str(repo), timeout=10))) == [Status.PASS]

    def test_section_filter(self, tmp_path):
        readme = "## One\n" + fenced("sh", "echo a") + "\n## Two\n" + fenced("sh", "echo b")
        report = run_check(CheckOptions(str(make_repo(tmp_path, readme)), section="two"))
        assert [r.step.command for r in report.results] == ["echo b"]

    def test_config_sections(self, tmp_path):
        readme = "## One\n" + fenced("sh", "echo a") + "\n## Two\n" + fenced("sh", "echo b")
        repo = make_repo(tmp_path, readme, **{"firstrun.toml": '[firstrun]\nsections = ["One"]\n'})
        assert [r.step.command for r in run_check(CheckOptions(str(repo))).results] == ["echo a"]


class TestUnsafeOptIn:
    readme = "## Setup\n" + fenced("sh", "touch /tmp/firstrun-optin-marker")

    def test_confirmed_unsafe_steps_run(self, tmp_path):
        marker = Path("/tmp/firstrun-optin-marker")
        marker.unlink(missing_ok=True)
        try:
            options = CheckOptions(str(make_repo(tmp_path, self.readme)), allow_unsafe=True)
            report = run_check(options, confirm_unsafe=lambda steps: True)
            assert statuses(report) == [Status.PASS]
            assert marker.exists()
        finally:
            marker.unlink(missing_ok=True)

    def test_declined_confirmation_skips_them(self, tmp_path):
        options = CheckOptions(str(make_repo(tmp_path, self.readme)), allow_unsafe=True)
        report = run_check(options, confirm_unsafe=lambda steps: False)
        assert statuses(report) == [Status.SKIPPED_UNSAFE]
        assert any("not confirmed" in warning for warning in report.warnings)

    def test_confirmation_lists_the_risky_steps(self, tmp_path):
        seen = []
        options = CheckOptions(str(make_repo(tmp_path, self.readme)), allow_unsafe=True)
        run_check(options, confirm_unsafe=lambda steps: seen.extend(steps) or False)
        assert [step.command for step in seen] == ["touch /tmp/firstrun-optin-marker"]

    def test_no_confirmation_requested_without_the_flag(self, tmp_path):
        def fail(steps):
            raise AssertionError("must not be asked")

        run_check(CheckOptions(str(make_repo(tmp_path, self.readme))), confirm_unsafe=fail)


class TestReportContents:
    def test_progress_callback_sees_every_step(self, tmp_path):
        readme = "## Setup\n" + fenced("sh", "echo a", "echo b")
        seen = []
        run_check(
            CheckOptions(str(make_repo(tmp_path, readme))),
            progress=lambda number, total, result: seen.append((number, total, result.status)),
        )
        assert seen == [(1, 2, Status.PASS), (2, 2, Status.PASS)]

    def test_readme_without_commands_warns(self, tmp_path):
        report = run_check(CheckOptions(str(make_repo(tmp_path, "# Nothing here\n"))))
        assert report.results == []
        assert any("No shell commands" in warning for warning in report.warnings)

    def test_precheck_warnings_are_included(self, tmp_path):
        readme = "# T\n" + fenced("sh", "cp .env.example .env")
        report = run_check(CheckOptions(str(make_repo(tmp_path, readme))))
        assert any(".env.example" in warning for warning in report.warnings)


class TestWorkspaceLifecycle:
    def test_workspace_is_removed_by_default(self, tmp_path):
        repo = make_repo(tmp_path, "## Setup\n" + fenced("sh", "echo a"))
        assert run_check(CheckOptions(str(repo))).kept_workspace is None

    def test_keep_workdir_preserves_the_copy(self, tmp_path):
        repo = make_repo(tmp_path, "## Setup\n" + fenced("sh", "touch created.txt"))
        report = run_check(CheckOptions(str(repo), keep_workdir=True))
        try:
            assert report.kept_workspace and (report.kept_workspace / "created.txt").exists()
            assert not (repo / "created.txt").exists()
        finally:
            if report.kept_workspace:
                shutil.rmtree(report.kept_workspace.parent)


class TestErrors:
    def test_missing_target(self, tmp_path):
        with pytest.raises(FirstrunError):
            run_check(CheckOptions(str(tmp_path / "missing")))

    def test_missing_readme(self, tmp_path):
        (tmp_path / "empty").mkdir()
        with pytest.raises(FileNotFoundError):
            run_check(CheckOptions(str(tmp_path / "empty")))

    def test_explicit_config_that_does_not_exist(self, tmp_path):
        repo = make_repo(tmp_path, "## Setup\n")
        with pytest.raises(ConfigError):
            run_check(CheckOptions(str(repo), config_path=tmp_path / "nope.toml"))

    def test_workspace_is_cleaned_up_when_the_readme_is_missing(self, tmp_path, monkeypatch):
        (tmp_path / "empty").mkdir()
        created = []
        real = __import__("firstrun.checker", fromlist=["create_workspace"]).create_workspace

        def spy(target):
            workspace = real(target)
            created.append(workspace)
            return workspace

        monkeypatch.setattr("firstrun.checker.create_workspace", spy)
        with pytest.raises(FileNotFoundError):
            run_check(CheckOptions(str(tmp_path / "empty")))
        assert created and not created[0].root.exists()


class TestPassEnv:
    readme = "## Setup\n" + fenced("sh", 'echo "[${FIRSTRUN_TEST_VAR:-unset}]"')

    def test_host_variables_are_hidden_by_default(self, tmp_path, monkeypatch):
        monkeypatch.setenv("FIRSTRUN_TEST_VAR", "visible")
        report = run_check(CheckOptions(str(make_repo(tmp_path, self.readme))))
        assert report.results[0].stdout.strip() == "[unset]"

    def test_cli_option_opts_in(self, tmp_path, monkeypatch):
        monkeypatch.setenv("FIRSTRUN_TEST_VAR", "visible")
        options = CheckOptions(
            str(make_repo(tmp_path, self.readme)), pass_env=("FIRSTRUN_TEST_VAR",)
        )
        assert run_check(options).results[0].stdout.strip() == "[visible]"

    def test_config_opts_in(self, tmp_path, monkeypatch):
        monkeypatch.setenv("FIRSTRUN_TEST_VAR", "visible")
        repo = make_repo(
            tmp_path,
            self.readme,
            **{"firstrun.toml": '[firstrun]\npass_env = ["FIRSTRUN_TEST_VAR"]\n'},
        )
        assert run_check(CheckOptions(str(repo))).results[0].stdout.strip() == "[visible]"


class TestSkippedDirectoryChanges:
    """If we skip `cd /somewhere`, later steps would run in the wrong directory."""

    def test_rest_of_the_section_is_not_run(self, tmp_path):
        readme = "## Quick start\n" + fenced("sh", "cd /tmp/elsewhere", "echo one", "echo two")
        readme += "\n## Other\n" + fenced("sh", "echo unaffected")
        report = run_check(CheckOptions(str(make_repo(tmp_path, readme))))
        assert statuses(report) == [
            Status.SKIPPED_UNSAFE,
            Status.NOT_RUN,
            Status.NOT_RUN,
            Status.PASS,
        ]
        assert "changes directory" in report.results[1].reason

    def test_skipping_something_that_does_not_cd_affects_nothing(self, tmp_path):
        readme = "## Setup\n" + fenced("sh", "sudo apt install x", "echo still runs")
        assert statuses(run_check(CheckOptions(str(make_repo(tmp_path, readme))))) == [
            Status.SKIPPED_UNSAFE,
            Status.PASS,
        ]
