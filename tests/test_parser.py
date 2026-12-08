import pytest

from firstrun.parser import (
    find_readme,
    has_placeholder,
    parse_readme,
    prerequisites_text,
    readme_headings,
)

from .helpers import fenced


def commands(markdown: str) -> list[str]:
    return [step.command for step in parse_readme(markdown)]


class TestExtraction:
    def test_each_command_is_its_own_step(self):
        text = "## Setup\n" + fenced("sh", "npm install", "npm run build", "npm start")
        assert commands(text) == ["npm install", "npm run build", "npm start"]

    @pytest.mark.parametrize("language", ["bash", "sh", "shell", "zsh", "console"])
    def test_shell_languages_are_recognised(self, language):
        assert commands(fenced(language, "$ echo hi")) == ["echo hi"]

    @pytest.mark.parametrize("language", ["python", "json", "yaml", "javascript"])
    def test_other_languages_are_ignored(self, language):
        assert commands(fenced(language, "echo hi")) == []

    def test_untagged_block_needs_a_prompt(self):
        assert commands(fenced("", "$ echo yes")) == ["echo yes"]
        assert commands(fenced("", "echo no prompt")) == []

    def test_prompt_prefix_is_stripped_in_tagged_blocks(self):
        assert commands(fenced("bash", "$ make test")) == ["make test"]

    def test_console_output_lines_are_dropped(self):
        text = fenced("console", "$ pip install x", "Collecting x", "Successfully installed x")
        assert commands(text) == ["pip install x"]

    def test_console_continuation_lines_without_prompt_are_kept(self):
        text = fenced("console", "$ docker build \\", "    -t demo .", "Sending context")
        assert commands(text) == ["docker build -t demo ."]

    def test_comment_only_and_blank_lines_are_skipped(self):
        assert commands(fenced("sh", "# install", "", "npm ci")) == ["npm ci"]

    def test_pasted_output_lines_are_skipped(self):
        assert commands(fenced("sh", "npm install", "added 120 packages")) == ["npm install"]

    def test_code_under_output_headings_is_ignored(self):
        assert commands("## Example output\n" + fenced("sh", "echo x")) == []

    def test_fences_inside_lists_are_found(self):
        text = "1. Install:\n\n   " + "```sh\n   npm ci\n   ```\n"
        assert commands(text) == ["npm ci"]


class TestLogicalCommands:
    def test_backslash_continuation_is_joined(self):
        assert commands(fenced("sh", "echo a \\", "  && echo b")) == ["echo a && echo b"]

    def test_open_quote_keeps_lines_together(self):
        result = commands(fenced("sh", 'python -c "', "print(1)", '"', "echo after"))
        assert len(result) == 2
        assert result[1] == "echo after"

    def test_apostrophe_in_trailing_comment_does_not_swallow_next_line(self):
        assert commands(fenced("sh", "npm ci  # don't panic", "npm test")) == [
            "npm ci  # don't panic",
            "npm test",
        ]

    def test_heredoc_is_one_command_with_its_body(self):
        text = fenced("sh", "cat > .env <<EOF", "KEY=value", "EOF", "echo done")
        assert commands(text) == ["cat > .env <<EOF\nKEY=value\nEOF", "echo done"]

    def test_and_chains_stay_one_step(self):
        assert commands(fenced("sh", "cd app && npm ci")) == ["cd app && npm ci"]


class TestLocationInfo:
    def test_section_is_nearest_preceding_heading(self):
        text = "# Top\n## One\n" + fenced("sh", "echo a") + "\n## Two\n" + fenced("sh", "echo b")
        assert [(s.section, s.command) for s in parse_readme(text)] == [
            ("One", "echo a"),
            ("Two", "echo b"),
        ]

    def test_commands_before_any_heading_are_unsectioned(self):
        assert parse_readme(fenced("sh", "echo a"))[0].section == "Unsectioned"

    def test_line_numbers_point_at_the_command_itself(self):
        text = "## Setup\n" + fenced("sh", "echo a", "echo b")
        # Line 1 heading, 2 fence, 3 and 4 the commands.
        assert [step.line for step in parse_readme(text)] == [3, 4]

    def test_continuation_reports_its_first_line(self):
        text = "## Setup\n" + fenced("sh", "echo a \\", "  && echo b")
        assert parse_readme(text)[0].line == 3


class TestPlaceholders:
    @pytest.mark.parametrize(
        "command",
        ["curl -H 'Auth: <your-token>' x", "export API_KEY=YOUR_API_KEY", "git clone <Your Repo>"],
    )
    def test_detected(self, command):
        assert has_placeholder(command)

    @pytest.mark.parametrize("command", ["python your_script.py", "echo hello", "npm run build"])
    def test_ordinary_commands_are_not_placeholders(self, command):
        assert not has_placeholder(command)


class TestFindReadme:
    def test_case_insensitive(self, tmp_path):
        (tmp_path / "rEaDmE.MD").write_text("# x")
        found = find_readme(tmp_path)
        assert found.path.name == "rEaDmE.MD"
        assert found.warning is None

    def test_markdown_wins_over_rst(self, tmp_path):
        (tmp_path / "README.rst").write_text("x")
        (tmp_path / "README.md").write_text("x")
        assert find_readme(tmp_path).path.name == "README.md"

    def test_rst_is_accepted_with_a_warning(self, tmp_path):
        (tmp_path / "README.rst").write_text("x")
        assert "not Markdown" in (find_readme(tmp_path).warning or "")

    def test_missing_readme_raises(self, tmp_path):
        with pytest.raises(FileNotFoundError):
            find_readme(tmp_path)


class TestHeadingsAndPrerequisites:
    def test_headings_report_level_and_title(self):
        headings = readme_headings("# A\n\n## B\n")
        assert [(h.level, h.title) for h in headings] == [(1, "A"), (2, "B")]

    def test_prerequisites_section_runs_until_next_same_level_heading(self):
        text = "## Prerequisites\n\nNode 20\n\n### Optional\n\nDocker\n\n## Install\n\nnpm ci\n"
        body = prerequisites_text(text)
        assert "Node 20" in body
        assert "Docker" in body
        assert "npm ci" not in body

    def test_no_prerequisites_section_gives_empty_text(self):
        assert prerequisites_text("## Install\n\nnpm ci\n") == ""
