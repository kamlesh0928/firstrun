from firstrun.models import Step
from firstrun.precheck import precheck


def step(command, line=1):
    return Step(command, "Setup", line)


def test_readme_without_setup_section_is_flagged(tmp_path):
    assert any("no installation" in w for w in precheck(tmp_path, "# Title\n\nHello.\n", []))


def test_setup_heading_satisfies_the_check(tmp_path):
    assert not any("no installation" in w for w in precheck(tmp_path, "## Installation\n", []))


def test_copying_a_file_that_does_not_exist_is_flagged_with_its_line(tmp_path):
    warnings = precheck(tmp_path, "## Setup\n", [step("cp .env.example .env", line=7)])
    assert any("Line 7" in w and ".env.example" in w for w in warnings)


def test_existing_file_is_fine(tmp_path):
    (tmp_path / ".env.example").write_text("")
    assert not any(
        ".env.example" in w
        for w in precheck(tmp_path, "## Setup\n", [step("cp .env.example .env")])
    )


def test_activating_a_venv_created_earlier_is_not_flagged(tmp_path):
    steps = [step("python -m venv .venv"), step("source .venv/bin/activate")]
    assert not any("activate" in w for w in precheck(tmp_path, "## Setup\n", steps))


def test_file_produced_by_an_earlier_step_is_not_flagged(tmp_path):
    steps = [step("npm run build && echo hi > out.txt"), step("cat out.txt")]
    assert not any("out.txt" in w for w in precheck(tmp_path, "## Setup\n", steps))


def test_checks_stop_after_the_readme_changes_directory(tmp_path):
    steps = [step("cd app"), step("cp .env.example .env")]
    assert not any(".env.example" in w for w in precheck(tmp_path, "## Setup\n", steps))


def test_runtime_not_in_prerequisites_is_flagged(tmp_path):
    (tmp_path / "package.json").write_text("{}")
    readme = "## Prerequisites\n\nA computer.\n\n## Setup\n"
    assert any("Node.js" in w for w in precheck(tmp_path, readme, []))


def test_runtime_named_in_prerequisites_is_fine(tmp_path):
    (tmp_path / "package.json").write_text("{}")
    readme = "## Prerequisites\n\nNode 20 or newer.\n\n## Setup\n"
    assert not any("Node.js" in w for w in precheck(tmp_path, readme, []))


def test_version_statement_anywhere_counts_when_there_is_no_prerequisites_section(tmp_path):
    (tmp_path / "requirements.txt").write_text("")
    assert not any(
        "Python" in w for w in precheck(tmp_path, "## Setup\n\nRequires Python 3.11+.\n", [])
    )


def test_unknown_project_type_raises_no_runtime_warning(tmp_path):
    assert not any("uses" in w for w in precheck(tmp_path, "## Setup\n", []))
