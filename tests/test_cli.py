import json
import os
import shutil
from pathlib import Path

import pytest
from typer.testing import CliRunner

from firstrun import __version__
from firstrun.cli import app

from .helpers import FIXTURES, fenced, strip_ansi

runner = CliRunner()

posix_only = pytest.mark.skipif(os.name == "nt", reason="native execution is POSIX-only")


def check(*arguments: str):
    return runner.invoke(app, ["check", *arguments, "--no-color"])


class TestBasics:
    def test_version(self):
        result = runner.invoke(app, ["--version"])
        assert result.exit_code == 0
        assert result.stdout.strip() == f"firstrun {__version__}"

    def test_help_describes_the_tool(self):
        result = runner.invoke(app, ["--help"])
        assert result.exit_code == 0
        assert "README" in result.stdout

    def test_check_help_lists_the_documented_flags(self):
        output = strip_ansi(runner.invoke(app, ["check", "--help"]).stdout)
        for flag in (
            "--pass-env",
            "--docker",
            "--timeout",
            "--unsafe",
            "--report",
            "--section",
            "--keep-workdir",
            "--no-color",
            "--config",
        ):
            assert flag in output

    def test_no_arguments_shows_help(self):
        assert "Usage" in runner.invoke(app, []).output


@posix_only
class TestExitCodes:
    def test_success_is_zero(self):
        result = check(str(FIXTURES / "good_repo"))
        assert result.exit_code == 0
        assert "4 of 4 steps passed." in result.stdout

    def test_failure_is_one(self):
        result = check(str(FIXTURES / "broken_repo"))
        assert result.exit_code == 1
        assert "0 of 2 steps passed. 2 failed." in result.stdout
        assert "cd backend" in result.stdout

    def test_skipped_unsafe_steps_alone_do_not_fail_the_run(self):
        result = check(str(FIXTURES / "unsafe_repo"))
        assert result.exit_code == 0
        assert "5 skipped for safety." in result.stdout

    def test_missing_directory_is_two(self, tmp_path):
        result = check(str(tmp_path / "nope"))
        assert result.exit_code == 2
        assert "does not exist" in result.output
        assert "Traceback" not in result.output

    def test_missing_readme_is_two(self, tmp_path):
        result = check(str(tmp_path))
        assert result.exit_code == 2
        assert "No README" in result.output

    def test_bad_report_extension_fails_before_running_anything(self, tmp_path):
        result = check(str(FIXTURES / "good_repo"), "--report", str(tmp_path / "r.txt"))
        assert result.exit_code == 2
        assert "[1/" not in result.output  # no step was started

    def test_missing_config_file_is_two(self, tmp_path):
        result = check(str(FIXTURES / "good_repo"), "--config", str(tmp_path / "nope.toml"))
        assert result.exit_code == 2
        assert "not found" in result.output

    def test_invalid_config_is_two_with_a_friendly_message(self, tmp_path):
        config = tmp_path / "bad.toml"
        config.write_text("[firstrun]\nwat = 1\n")
        result = check(str(FIXTURES / "good_repo"), "--config", str(config))
        assert result.exit_code == 2
        assert "Unknown [firstrun] key" in result.output

    def test_docker_without_docker_installed_is_two(self, monkeypatch):
        monkeypatch.setattr("firstrun.cli.shutil.which", lambda name: None)
        result = check(str(FIXTURES / "good_repo"), "--docker")
        assert result.exit_code == 2
        assert "docker" in result.output


@posix_only
class TestOutputAndReports:
    def test_json_report_is_written(self, tmp_path):
        path = tmp_path / "out.json"
        result = check(str(FIXTURES / "broken_repo"), "--report", str(path))
        assert result.exit_code == 1
        data = json.loads(path.read_text())
        assert data["summary"]["counts"]["FAIL"] == 2

    def test_markdown_report_is_written(self, tmp_path):
        path = tmp_path / "out.md"
        check(str(FIXTURES / "good_repo"), "--report", str(path))
        assert "# firstrun report" in path.read_text()

    def test_no_color_output_contains_no_escape_codes(self):
        assert "\x1b" not in check(str(FIXTURES / "broken_repo")).stdout

    def test_no_color_environment_variable_is_respected(self, monkeypatch):
        monkeypatch.setenv("NO_COLOR", "1")
        result = runner.invoke(app, ["check", str(FIXTURES / "good_repo")])
        assert "\x1b" not in result.stdout

    def test_progress_goes_to_stderr_not_stdout(self):
        result = runner.invoke(app, ["check", str(FIXTURES / "good_repo"), "--no-color"])
        assert "[1/4]" in result.stderr
        assert "[1/4]" not in result.stdout

    def test_keep_workdir_prints_the_path(self, tmp_path):
        result = check(str(FIXTURES / "good_repo"), "--keep-workdir")
        line = next(line for line in result.stdout.splitlines() if "Workspace kept at" in line)
        kept = Path(line.split("Workspace kept at ")[1].strip())
        try:
            assert kept.is_dir()
        finally:
            shutil.rmtree(kept.parent, ignore_errors=True)

    def test_section_flag(self, tmp_path):
        repo = tmp_path / "r"
        repo.mkdir()
        (repo / "README.md").write_text(
            "## A\n" + fenced("sh", "echo a") + "\n## B\n" + fenced("sh", "echo b")
        )
        result = check(str(repo), "--section", "B")
        assert "1 of 1 steps passed." in result.stdout


@posix_only
class TestUnsafeConfirmation:
    @pytest.fixture
    def repo(self, tmp_path):
        directory = tmp_path / "r"
        directory.mkdir()
        (directory / "README.md").write_text(
            "## A\n" + fenced("sh", "touch /tmp/firstrun-cli-marker")
        )
        return directory

    @pytest.fixture(autouse=True)
    def clean_marker(self):
        marker = Path("/tmp/firstrun-cli-marker")
        marker.unlink(missing_ok=True)
        yield marker
        marker.unlink(missing_ok=True)

    def test_yes_flag_runs_unsafe_steps(self, repo, clean_marker):
        result = check(str(repo), "--unsafe", "--yes")
        assert result.exit_code == 0
        assert clean_marker.exists()
        assert "NOT a security sandbox" in result.stderr

    def test_non_interactive_run_without_yes_skips_them(self, repo, clean_marker):
        result = check(str(repo), "--unsafe")
        assert not clean_marker.exists()
        assert "pass --yes" in result.stderr


def test_python_dash_m_entry_point(tmp_path):
    import subprocess
    import sys

    completed = subprocess.run(
        [sys.executable, "-m", "firstrun", "--version"], capture_output=True, text=True, check=False
    )
    assert completed.returncode == 0
    assert completed.stdout.startswith("firstrun")


@posix_only
def test_pass_env_flag_reaches_the_steps(tmp_path, monkeypatch):
    repo = tmp_path / "r"
    repo.mkdir()
    (repo / "README.md").write_text("## A\n" + fenced("sh", 'test "$FIRSTRUN_CLI_VAR" = yes'))
    monkeypatch.setenv("FIRSTRUN_CLI_VAR", "yes")
    assert check(str(repo)).exit_code == 1
    assert check(str(repo), "--pass-env", "FIRSTRUN_CLI_VAR").exit_code == 0
