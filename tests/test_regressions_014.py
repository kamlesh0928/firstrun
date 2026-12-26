"""Regression tests for the problems found by running firstrun on 14 popular repositories."""

import os

import pytest

from firstrun.checker import CheckOptions, run_check
from firstrun.classifier import classify
from firstrun.diagnose import (
    DiagnosisContext,
    command_not_found,
    docker_state_not_shared,
    step_order,
)
from firstrun.models import Classification, Status, Step
from firstrun.parser import has_placeholder, parse_readme
from firstrun.precheck import precheck
from firstrun.runner import docker_image, strip_docker_noise

from .helpers import fenced

posix_only = pytest.mark.skipif(os.name == "nt", reason="native execution is POSIX-only")


def commands(markdown: str) -> list[str]:
    return [step.command for step in parse_readme(markdown)]


class TestPlaceholders:
    @pytest.mark.parametrize(
        "command",
        [
            "black {source_file_or_directory}",
            "vim **<TAB>",
            "git clone <project-name>",
            "cat <path_to_file>",
            "echo <API_KEY>",
            "cp <username> x",
            "run {{ name }}",
        ],
    )
    def test_detected(self, command):
        assert has_placeholder(command)

    @pytest.mark.parametrize(
        "command",
        ["echo ${HOME}", "awk '{print}'", "echo {a,b}", "wc -l < in.txt > out.txt", "npm test"],
    )
    def test_real_shell_syntax_is_not_a_placeholder(self, command):
        assert not has_placeholder(command)


class TestMultiLineCommands:
    def test_function_with_case_is_one_step(self):
        body = [
            "_fzf_comprun() {",
            '  case "$1" in',
            "    cd)  fzf --preview 'tree -C {}' ;;",
            "    *)   fzf ;;",
            "  esac",
            "}",
            "echo done",
        ]
        result = commands(fenced("sh", *body))
        assert len(result) == 2
        assert result[0].endswith("}")

    def test_if_and_for_blocks(self):
        result = commands(
            fenced(
                "bash", "if true; then", "  echo a", "fi", "for i in 1 2; do", " echo $i", "done"
            )
        )
        assert len(result) == 2

    def test_trailing_and_leading_operators(self):
        result = commands(
            fenced("sh", "cat a |", "  grep b", "echo x", "  | wc -l", "ls &&", "pwd")
        )
        assert result == [
            "cat a |\n  grep b",
            "echo x | wc -l",
            "ls &&\npwd",
        ]

    def test_command_substitution_across_lines(self):
        assert len(commands(fenced("sh", "echo $(date", ")", "ls"))) == 2

    def test_plain_lines_stay_separate(self):
        assert commands(fenced("sh", "npm install", "npm test")) == ["npm install", "npm test"]

    def test_unclosed_block_is_capped(self):
        result = commands(fenced("sh", "if true; then", *["echo x"] * 80))
        assert len(result) >= 1


class TestFenceDetection:
    @pytest.mark.parametrize("tag", ["shell-session", "shellsession", "terminal"])
    def test_extra_session_tags(self, tag):
        assert commands(fenced(tag, "$ npm install", "added 5 packages")) == ["npm install"]

    def test_untagged_block_of_known_commands(self):
        assert commands(fenced("", "npm install", "npm test")) == ["npm install", "npm test"]

    def test_untagged_prose_is_not_commands(self):
        assert commands(fenced("", "Hello world", "npm install")) == []

    def test_untagged_output_is_not_commands(self):
        assert commands(fenced("", "{", '  "a": 1', "}")) == []


class TestFilesShownInReadme:
    README = (
        "## Run\nCreate a file `main.go`:\n\n"
        + fenced("go", "package main")
        + fenced("sh", "go run main.go")
    )

    def test_step_records_the_readme_only_file(self):
        (step,) = parse_readme(self.README)
        assert step.readme_files == ("main.go",)

    def test_first_line_comment_names_the_file(self):
        readme = fenced("python", "# app.py", "x = 1") + fenced("sh", "flask --app app run")
        (step,) = parse_readme(readme)
        assert step.readme_files == ("app.py",)

    @posix_only
    def test_step_is_skipped_not_failed(self, tmp_path):
        (tmp_path / "README.md").write_text(self.README)
        report = run_check(CheckOptions(str(tmp_path)))
        assert [r.status for r in report.results] == [Status.SKIPPED_README_FILE]
        assert not report.has_failures

    @posix_only
    def test_runs_when_the_file_exists(self, tmp_path):
        (tmp_path / "README.md").write_text(
            "Save as `hello.sh`:\n\n" + fenced("text", "echo hi") + fenced("sh", "bash hello.sh")
        )
        (tmp_path / "hello.sh").write_text("echo hi\n")
        report = run_check(CheckOptions(str(tmp_path)))
        assert [r.status for r in report.results] == [Status.PASS]


@posix_only
class TestOptionalSections:
    README = "## Deploy your app (optional)\n" + fenced("sh", "echo deploy")

    def test_skipped_by_default(self, tmp_path):
        (tmp_path / "README.md").write_text(self.README)
        report = run_check(CheckOptions(str(tmp_path)))
        assert [r.status for r in report.results] == [Status.SKIPPED_OPTIONAL]

    def test_included_on_request(self, tmp_path):
        (tmp_path / "README.md").write_text(self.README)
        report = run_check(CheckOptions(str(tmp_path), include_optional=True))
        assert [r.status for r in report.results] == [Status.PASS]


@posix_only
class TestTimeout:
    def test_timeout_is_labelled_inconclusive_with_a_hint(self, tmp_path):
        (tmp_path / "README.md").write_text("## Setup\n" + fenced("sh", "sleep 5"))
        report = run_check(CheckOptions(str(tmp_path), timeout=1))
        (result,) = report.results
        assert result.status is Status.TIMEOUT
        assert "--timeout" in result.reason
        assert result.diagnoses[0].title.startswith("Inconclusive")
        assert result.diagnoses[0].readme_fix is None


class TestDocker:
    def test_noise_is_removed(self):
        text = "\n".join(
            [
                "Unable to find image 'node:20' locally",
                "20: Pulling from library/node",
                "a1b2c3d4e5f6: Pulling fs layer",
                "a1b2c3d4e5f6: Pull complete",
                "Digest: sha256:abcdef",
                "Status: Downloaded newer image for node:20",
                "npm ERR! real error",
            ]
        )
        assert strip_docker_noise(text) == "npm ERR! real error"

    def test_java_projects_get_a_maven_image(self, tmp_path):
        (tmp_path / "mvnw").write_text("")
        (tmp_path / "pom.xml").write_text("")
        assert docker_image(tmp_path).startswith("maven:")

    @posix_only
    def test_docker_steps_are_skipped_inside_docker_mode(self, tmp_path, monkeypatch):
        (tmp_path / "README.md").write_text(fenced("sh", "docker compose up"))
        monkeypatch.setattr("firstrun.runner.run_step", lambda *a, **k: pytest.fail("ran"))
        report = run_check(CheckOptions(str(tmp_path), docker=True))
        assert [r.status for r in report.results] == [Status.SKIPPED_DOCKER]


class TestClassifier:
    def test_httpie_offline_is_safe(self):
        assert classify("http --offline pie.dev/get").classification is Classification.SAFE

    def test_httpie_online_is_not_run_by_default(self):
        assert classify("http pie.dev/get").classification is Classification.UNSAFE


class TestDiagnosisAndPrecheck:
    def _context(self, tmp_path, steps, index):
        return DiagnosisContext(
            step=steps[index],
            output="Cannot find module 'x'",
            repo=tmp_path,
            cwd=tmp_path,
            readme="",
            all_steps=steps,
            step_index=index,
        )

    def test_consumer_install_after_is_not_wrong_order(self, tmp_path):
        steps = [Step("npm run build", "A", 1), Step("npm i --save lodash", "B", 2)]
        diagnosis = step_order(self._context(tmp_path, steps, 0))
        assert diagnosis is not None
        assert diagnosis.title == "Dependencies are never installed"

    def test_bare_install_after_is_wrong_order(self, tmp_path):
        steps = [Step("npm run build", "A", 1), Step("npm install", "B", 2)]
        diagnosis = step_order(self._context(tmp_path, steps, 0))
        assert diagnosis is not None
        assert diagnosis.title == "Steps are in the wrong order"

    def test_run_locally_heading_counts_as_setup(self, tmp_path):
        readme = "# App\n## Run Petclinic locally\n" + fenced("sh", "./mvnw spring-boot:run")
        assert not any("no installation" in w for w in precheck(tmp_path, readme, []))


class TestSecondRound:
    """Problems that showed up in the second run over the same 14 repositories."""

    def test_code_block_language_marks_unnamed_files(self):
        readme = fenced("go", "package main", "func main() {}") + fenced("sh", "go run main.go")
        (step,) = parse_readme(readme)
        assert step.readme_files == ("main.go",)

    def test_indented_code_block_with_prompt_is_found(self):
        assert commands("Run it:\n\n    $ docker compose down\n") == ["docker compose down"]

    @pytest.mark.parametrize(
        "command",
        ["./mvnw spring-boot:run", "./gradlew bootRun", "mvn quarkus:dev"],
    )
    def test_java_servers_are_long_running(self, command):
        assert classify(command).classification is Classification.LONG_RUNNING

    @posix_only
    @pytest.mark.parametrize(
        "command",
        ["npm install axios", "yarn add axios@1.2.3", "npm i --save axios", "pnpm add axios"],
    )
    def test_installing_the_project_by_name_is_skipped(self, tmp_path, command):
        (tmp_path / "package.json").write_text('{"name": "axios"}')
        (tmp_path / "README.md").write_text(fenced("sh", command))
        report = run_check(CheckOptions(str(tmp_path)))
        assert [r.status for r in report.results] == [Status.SKIPPED_PUBLISHED]
        assert not report.has_failures

    @posix_only
    def test_pip_install_of_the_project_is_skipped_but_other_packages_are_not(self, tmp_path):
        (tmp_path / "pyproject.toml").write_text('[project]\nname = "Requests"\n')
        (tmp_path / "README.md").write_text(
            fenced("sh", "python -m pip install requests[security]==2.0")
        )
        report = run_check(CheckOptions(str(tmp_path)))
        assert [r.status for r in report.results] == [Status.SKIPPED_PUBLISHED]

    @posix_only
    def test_image_builds_are_skipped_in_docker_mode(self, tmp_path, monkeypatch):
        (tmp_path / "README.md").write_text(fenced("sh", "./mvnw spring-boot:build-image"))
        monkeypatch.setattr("firstrun.runner.run_step", lambda *a, **k: pytest.fail("ran"))
        report = run_check(CheckOptions(str(tmp_path), docker=True))
        assert [r.status for r in report.results] == [Status.SKIPPED_DOCKER]

    def test_own_command_gets_an_install_hint(self, tmp_path):
        (tmp_path / "pyproject.toml").write_text(
            '[project]\nname = "flask"\n[project.scripts]\nflask = "flask.cli:main"\n'
        )
        step = Step("flask run", "A", 1)
        context = DiagnosisContext(
            step=step,
            output="bash: line 1: flask: command not found",
            repo=tmp_path,
            cwd=tmp_path,
            readme="",
            all_steps=[step],
            step_index=0,
        )
        diagnosis = command_not_found(context)
        assert diagnosis is not None
        assert "only exists after the project is installed" in diagnosis.title
        assert "pip install -e ." in (diagnosis.readme_fix or "")

    def test_docker_does_not_keep_rustup_targets(self, tmp_path):
        steps = [
            Step("rustup target add x86_64-unknown-linux-musl", "A", 1),
            Step("cargo build --target x86_64-unknown-linux-musl", "A", 2),
        ]
        context = DiagnosisContext(
            step=steps[1],
            output="error[E0463]: can't find crate for `core`\nthe target may not be installed",
            repo=tmp_path,
            cwd=tmp_path,
            readme="",
            all_steps=steps,
            step_index=1,
            docker=True,
        )
        diagnosis = docker_state_not_shared(context)
        assert diagnosis is not None
        assert diagnosis.readme_fix is None
