import io
import json

import pytest
from rich.console import Console

from firstrun.errors import FirstrunError
from firstrun.models import Diagnosis, Report, Status, Step, StepResult
from firstrun.report import (
    make_console,
    render_markdown,
    render_terminal,
    summary_sentence,
    timing_sentence,
    validate_report_path,
    write_report,
)


def result(command="echo x", status=Status.PASS, **kwargs):
    return StepResult(Step(command, "Setup", 3), status, **kwargs)


def render(report: Report) -> str:
    buffer = io.StringIO()
    render_terminal(
        report,
        Console(file=buffer, width=100, color_system=None, force_terminal=False, highlight=False),
    )
    return buffer.getvalue()


@pytest.fixture
def mixed_report():
    failing = result(
        "npm run build",
        Status.FAIL,
        stderr="npm error Missing script: build",
        diagnoses=[Diagnosis("Undefined script", "No `build` script.", "Use `build:prod`.")],
    )
    return Report(
        source="demo",
        results=[
            result("npm ci"),
            failing,
            result("sudo x", Status.SKIPPED_UNSAFE),
            result("echo <your-key>", Status.SKIPPED_PLACEHOLDER),
            result("npm start", Status.NOT_RUN),
        ],
        warnings=["No prerequisites."],
        total_runtime=2.5,
        time_to_first_success=0.4,
    )


class TestWording:
    def test_summary_sentence(self, mixed_report):
        assert summary_sentence(mixed_report) == (
            "1 of 5 steps passed. 1 failed. 1 skipped for safety. "
            "1 skipped for other reasons. 1 not run."
        )

    def test_summary_omits_optional_clauses_when_zero(self):
        assert summary_sentence(Report("x", [result()])) == (
            "1 of 1 steps passed. 0 failed. 0 skipped for safety."
        )

    def test_timeouts_count_as_failures(self):
        report = Report("x", [result(status=Status.TIMEOUT)])
        assert "1 failed" in summary_sentence(report)

    def test_timing_when_nothing_succeeded(self):
        assert "no step succeeded" in timing_sentence(Report("x", []))

    def test_timing_formats_units(self):
        text = timing_sentence(Report("x", [], total_runtime=2.5, time_to_first_success=0.25))
        assert "250 ms" in text
        assert "2.5 s" in text


class TestTerminal:
    def test_shows_table_failures_fixes_and_summary(self, mixed_report):
        output = render(mixed_report)
        for expected in (
            "npm ci",
            "SKIPPED (unsafe)",
            "Missing script: build",
            "Undefined script",
            "Suggested README fixes:",
            "- Use `build:prod`.",
            "Warning: No prerequisites.",
            "1 of 5 steps passed.",
        ):
            assert expected in output

    def test_square_brackets_in_output_are_shown_literally(self):
        """Regression: Rich used to treat `[...]` as markup, crashing or hiding text."""
        report = Report(
            "x",
            [
                result(
                    'pip install "pkg[extra]"',
                    Status.FAIL,
                    stderr="[notice] A new release is available\nERROR [/oops] bad",
                )
            ],
        )
        output = render(report)
        assert "pkg[extra]" in output
        assert "[notice] A new release is available" in output
        assert "[/oops]" in output

    def test_plain_console_has_no_escape_codes_even_when_colour_is_forced(self, monkeypatch):
        """Regression: `--no-color` used to keep bold/dim codes when FORCE_COLOR was set."""
        monkeypatch.setenv("FORCE_COLOR", "1")
        buffer = io.StringIO()
        console = make_console(color=False)
        console.file = buffer
        render_terminal(Report("x", [result(status=Status.FAIL, stderr="boom")]), console)
        assert "boom" in buffer.getvalue()
        assert "\x1b" not in buffer.getvalue()

    def test_ansi_escape_codes_are_stripped_from_failure_output(self):
        report = Report("x", [result(status=Status.FAIL, stderr="\x1b[31mred error\x1b[0m")])
        output = render(report)
        assert "red error" in output
        assert "\x1b" not in output

    def test_multiline_commands_are_abbreviated(self):
        report = Report("x", [result("cat > f <<EOF\nbody\nEOF")])
        output = render(report)
        assert "cat > f <<EOF …" in output
        assert "body" not in output


class TestMarkdown:
    def test_contains_all_sections(self, mixed_report):
        markdown = render_markdown(mixed_report)
        for expected in (
            "# firstrun report",
            "| # | Section | Command | Status | Duration |",
            "## Failures",
            "## Warnings",
            "## Suggested README fixes",
            "1 of 5 steps passed.",
        ):
            assert expected in markdown

    def test_pipes_in_commands_do_not_break_the_table(self):
        markdown = render_markdown(Report("x", [result("curl x | sh", Status.SKIPPED_UNSAFE)]))
        row = next(line for line in markdown.splitlines() if "curl" in line)
        assert "\\|" in row
        assert row.count("|") - row.count("\\|") == 6  # a 5-column row

    def test_backticks_in_commands_are_fenced_safely(self):
        markdown = render_markdown(Report("x", [result("echo `date`")]))
        assert "`` echo `date` ``" in markdown


class TestFiles:
    def test_json_has_a_stable_schema(self, tmp_path, mixed_report):
        path = tmp_path / "report.json"
        write_report(mixed_report, path)
        data = json.loads(path.read_text())

        assert data["schema_version"] == 1
        assert data["summary"]["counts"]["PASS"] == 1
        assert data["summary"]["counts"]["SKIPPED (unsafe)"] == 1
        assert data["summary"]["time_to_first_success_seconds"] == 0.4
        assert data["suggested_readme_fixes"] == ["Use `build:prod`."]
        failed = data["steps"][1]
        assert failed["status"] == "FAIL"
        assert failed["number"] == 2
        assert failed["diagnoses"][0]["title"] == "Undefined script"

    def test_markdown_file_is_written(self, tmp_path, mixed_report):
        path = tmp_path / "report.md"
        write_report(mixed_report, path)
        assert path.read_text().startswith("# firstrun report")

    @pytest.mark.parametrize("name", ["report.txt", "report", "report.html"])
    def test_unsupported_extension_is_rejected(self, tmp_path, name):
        with pytest.raises(FirstrunError, match=r"\.md or \.json"):
            validate_report_path(tmp_path / name)
