import json

import pytest

from firstrun import diagnose as diagnose_module
from firstrun.diagnose import (
    DiagnosisContext,
    command_not_found,
    dependency_conflict,
    diagnose,
    installed_dependency_not_found,
    missing_environment,
    missing_system_dependency,
    port_in_use,
    runtime_version_mismatch,
    step_order,
    tls_certificate_error,
    undefined_script,
    wrong_working_directory,
)
from firstrun.models import Step


def make_context(
    repo,
    command="npm start",
    output="",
    *,
    readme="# Demo\n",
    steps=None,
    index=0,
    cwd=None,
    probe=lambda runtime: None,
):
    step = Step(command, "Setup", 1)
    return DiagnosisContext(
        step=step,
        output=output,
        repo=repo,
        cwd=cwd or repo,
        readme=readme,
        all_steps=steps or [step],
        step_index=index,
        probe_version=probe,
    )


class TestCommandNotFound:
    @pytest.mark.parametrize(
        "output",
        [
            "bash: line 1: pnpm: command not found",
            "sh: 1: pnpm: not found",
            "'pnpm' is not recognized as an internal or external command",
            "Error: spawn pnpm ENOENT",
        ],
    )
    def test_shell_and_node_phrasings(self, tmp_path, output):
        diagnosis = command_not_found(make_context(tmp_path, output=output))
        assert diagnosis and "pnpm" in diagnosis.title

    def test_undocumented_tool_asks_for_a_prerequisite(self, tmp_path):
        diagnosis = command_not_found(make_context(tmp_path, output="pnpm: command not found"))
        assert diagnosis and diagnosis.readme_fix and "Prerequisites" in diagnosis.readme_fix

    def test_documented_tool_needs_no_readme_change(self, tmp_path):
        readme = "## Prerequisites\n\n- pnpm 9\n"
        diagnosis = command_not_found(
            make_context(tmp_path, output="pnpm: command not found", readme=readme)
        )
        assert diagnosis and diagnosis.readme_fix is None

    def test_mention_outside_prerequisites_does_not_count(self, tmp_path):
        readme = "## Prerequisites\n\nNode\n\n## Usage\n\nWe love pnpm.\n"
        diagnosis = command_not_found(
            make_context(tmp_path, output="pnpm: command not found", readme=readme)
        )
        assert diagnosis and diagnosis.readme_fix

    def test_tool_the_project_installs_itself_is_not_a_missing_prerequisite(self, tmp_path):
        # Regression: firstrun used to tell its own author to list `pytest` under
        # Prerequisites, although pyproject.toml already declares it.
        (tmp_path / "pyproject.toml").write_text(
            '[project]\nname = "demo"\n[project.optional-dependencies]\ndev = ["pytest>=8"]\n'
        )
        context = make_context(tmp_path, "pytest", "bash: line 1: pytest: command not found")
        assert command_not_found(context) is None

    def test_compilers_are_left_to_the_system_dependency_rule(self, tmp_path):
        assert command_not_found(make_context(tmp_path, output="gcc: command not found")) is None

    def test_unrelated_output(self, tmp_path):
        assert command_not_found(make_context(tmp_path, output="all good")) is None


class TestInstalledDependencyNotFound:
    NOT_FOUND = "bash: line 1: pytest: command not found"
    PYPROJECT = '[project]\nname = "demo"\n[project.optional-dependencies]\ndev = ["pytest>=8"]\n'

    def steps(self, *commands):
        return [Step(command, "Development", number) for number, command in enumerate(commands, 1)]

    def context(self, repo, *commands, index=None):
        steps = self.steps(*commands)
        index = len(steps) - 1 if index is None else index
        return make_context(repo, steps[index].command, self.NOT_FOUND, steps=steps, index=index)

    def test_install_ran_earlier_so_the_install_did_not_reach_this_step(self, tmp_path):
        (tmp_path / "pyproject.toml").write_text(self.PYPROJECT)
        context = self.context(tmp_path, 'pip install -e ".[dev]"', "pytest")

        diagnosis = installed_dependency_not_found(context)

        assert diagnosis and "project dependency" in diagnosis.title
        assert "pyproject.toml" in diagnosis.explanation
        assert diagnosis.readme_fix is None  # the README may be fine; do not blame it

    def test_no_install_step_before_it_asks_for_one(self, tmp_path):
        (tmp_path / "pyproject.toml").write_text(self.PYPROJECT)
        diagnosis = installed_dependency_not_found(self.context(tmp_path, "pytest"))
        assert diagnosis and "never installed" in diagnosis.title
        assert diagnosis.readme_fix and "install step" in diagnosis.readme_fix

    def test_an_install_that_only_comes_later_does_not_count(self, tmp_path):
        (tmp_path / "pyproject.toml").write_text(self.PYPROJECT)
        context = self.context(tmp_path, "pytest", "pip install -e .[dev]", index=0)
        diagnosis = installed_dependency_not_found(context)
        assert diagnosis and "never installed" in diagnosis.title

    def test_node_dev_dependency_is_recognised(self, tmp_path):
        (tmp_path / "package.json").write_text(json.dumps({"devDependencies": {"vitest": "^2"}}))
        steps = self.steps("npm ci", "vitest run")
        context = make_context(
            tmp_path,
            "vitest run",
            "sh: 1: vitest: not found",
            steps=steps,
            index=1,
        )
        diagnosis = installed_dependency_not_found(context)
        assert diagnosis and "package.json" in diagnosis.explanation

    def test_tool_the_project_does_not_declare_is_left_to_the_prerequisite_rule(self, tmp_path):
        (tmp_path / "pyproject.toml").write_text(self.PYPROJECT)
        context = make_context(tmp_path, "pnpm i", "bash: line 1: pnpm: command not found")
        assert installed_dependency_not_found(context) is None
        assert command_not_found(context) is not None

    def test_tool_reached_through_another_command_is_left_to_the_step_order_rule(self, tmp_path):
        (tmp_path / "package.json").write_text(json.dumps({"devDependencies": {"vite": "^5"}}))
        context = make_context(tmp_path, "npm run dev", "sh: 1: vite: not found")
        assert installed_dependency_not_found(context) is None

    def test_full_pipeline_reports_exactly_one_missing_tool_diagnosis(self, tmp_path):
        (tmp_path / "pyproject.toml").write_text(self.PYPROJECT)
        diagnoses = diagnose(self.context(tmp_path, 'pip install -e ".[dev]"', "pytest"))
        titles = [diagnosis.title for diagnosis in diagnoses]
        assert len([title for title in titles if "pytest" in title]) == 1
        assert not any("not listed as a prerequisite" in title for title in titles)


class TestMissingEnvironment:
    def test_suggests_copying_an_unmentioned_template(self, tmp_path):
        (tmp_path / ".env.example").write_text("DATABASE_URL=\n")
        diagnosis = missing_environment(make_context(tmp_path, output="DATABASE_URL is not set"))
        assert diagnosis and diagnosis.readme_fix
        assert "cp .env.example .env" in diagnosis.readme_fix

    def test_template_missing_the_variable(self, tmp_path):
        (tmp_path / ".env.example").write_text("OTHER=1\n")
        diagnosis = missing_environment(
            make_context(tmp_path, output="DATABASE_URL is not set", readme="cp .env.example .env")
        )
        assert diagnosis and diagnosis.readme_fix == "Add DATABASE_URL to .env.example."

    def test_no_template_at_all(self, tmp_path):
        diagnosis = missing_environment(
            make_context(tmp_path, output="Missing required environment variable: API_KEY")
        )
        assert diagnosis and "API_KEY" in diagnosis.title
        assert diagnosis.readme_fix and ".env.example" in diagnosis.readme_fix

    def test_key_error_counts_only_with_environ_in_traceback(self, tmp_path):
        traceback = "os.environ['SECRET_KEY']\nKeyError: 'SECRET_KEY'"
        assert missing_environment(make_context(tmp_path, output=traceback))
        assert missing_environment(make_context(tmp_path, output="KeyError: 'SECRET_KEY'")) is None

    def test_node_style_message(self, tmp_path):
        assert missing_environment(
            make_context(tmp_path, output="process.env.API_URL is undefined")
        )

    def test_unrelated_output(self, tmp_path):
        assert missing_environment(make_context(tmp_path, output="syntax error")) is None


class TestRuntimeVersionMismatch:
    def test_reports_required_and_found(self, tmp_path):
        (tmp_path / ".nvmrc").write_text("20")
        diagnosis = runtime_version_mismatch(
            make_context(tmp_path, "npm ci", probe=lambda runtime: (18, 19, 0))
        )
        assert diagnosis
        assert "Requires Node 20" in diagnosis.explanation
        assert "found Node 18.19.0" in diagnosis.explanation

    def test_satisfied_requirement_is_silent(self, tmp_path):
        (tmp_path / ".nvmrc").write_text("20")
        assert (
            runtime_version_mismatch(make_context(tmp_path, "npm ci", probe=lambda r: (20, 1)))
            is None
        )

    def test_unrelated_tools_are_ignored(self, tmp_path):
        (tmp_path / ".nvmrc").write_text("20")
        assert (
            runtime_version_mismatch(make_context(tmp_path, "make", probe=lambda r: (18,))) is None
        )

    def test_no_readme_fix_when_version_already_documented(self, tmp_path):
        (tmp_path / ".nvmrc").write_text("20")
        diagnosis = runtime_version_mismatch(
            make_context(tmp_path, "npm ci", readme="Requires Node 20+", probe=lambda r: (18,))
        )
        assert diagnosis and diagnosis.readme_fix is None

    def test_python_minimum(self, tmp_path):
        (tmp_path / "pyproject.toml").write_text('[project]\nrequires-python = ">=3.12"\n')
        diagnosis = runtime_version_mismatch(
            make_context(tmp_path, "pip install -e .", probe=lambda r: (3, 10, 4))
        )
        assert diagnosis and "Python 3.12+" in diagnosis.explanation


class TestUndefinedScript:
    def test_npm_script_with_close_match(self, tmp_path):
        (tmp_path / "package.json").write_text(
            json.dumps({"scripts": {"build:prod": "x", "test": "y"}})
        )
        diagnosis = undefined_script(make_context(tmp_path, "npm run build"))
        assert diagnosis
        assert "`build`" in diagnosis.explanation
        assert "Did you mean `build:prod`" in diagnosis.explanation

    def test_defined_script_is_fine(self, tmp_path):
        (tmp_path / "package.json").write_text(json.dumps({"scripts": {"build": "x"}}))
        assert undefined_script(make_context(tmp_path, "npm run build")) is None

    def test_npm_start_shorthand_is_checked_too(self, tmp_path):
        (tmp_path / "package.json").write_text(json.dumps({"scripts": {"dev": "x"}}))
        diagnosis = undefined_script(make_context(tmp_path, "npm start"))
        assert diagnosis and "`start`" in diagnosis.explanation

    def test_yarn_shorthand_checks_scripts_but_not_builtins(self, tmp_path):
        (tmp_path / "package.json").write_text(json.dumps({"scripts": {}}))
        assert undefined_script(make_context(tmp_path, "yarn lint"))
        assert undefined_script(make_context(tmp_path, "yarn install")) is None

    def test_make_target(self, tmp_path):
        (tmp_path / "Makefile").write_text(
            "VERSION := 1\n.PHONY: test\ntest:\n\techo\nbuild: deps\n\techo\n"
        )
        assert undefined_script(make_context(tmp_path, "make deploy"))
        assert undefined_script(make_context(tmp_path, "make build")) is None
        assert undefined_script(make_context(tmp_path, "make test")) is None
        assert undefined_script(make_context(tmp_path, "make VERSION")) is not None  # not a target

    def test_just_recipe(self, tmp_path):
        (tmp_path / "justfile").write_text("default:\n  echo\n\ntest arg:\n  echo\n")
        assert undefined_script(make_context(tmp_path, "just lint"))
        assert undefined_script(make_context(tmp_path, "just test")) is None

    def test_poe_task(self, tmp_path):
        (tmp_path / "pyproject.toml").write_text('[tool.poe.tasks]\ntest = "pytest"\n')
        assert undefined_script(make_context(tmp_path, "poe lint"))
        assert undefined_script(make_context(tmp_path, "poe test")) is None

    def test_missing_manifest_is_not_this_rules_problem(self, tmp_path):
        assert undefined_script(make_context(tmp_path, "npm run build")) is None

    def test_looks_in_the_working_directory_first(self, tmp_path):
        sub = tmp_path / "web"
        sub.mkdir()
        (sub / "package.json").write_text(json.dumps({"scripts": {"dev": "x"}}))
        assert undefined_script(make_context(tmp_path, "npm run dev", cwd=sub)) is None


class TestPortInUse:
    def test_extracts_the_port(self, tmp_path):
        diagnosis = port_in_use(
            make_context(
                tmp_path, output="Error: listen EADDRINUSE: address already in use :::3000"
            )
        )
        assert diagnosis and "3000" in diagnosis.explanation

    def test_python_phrasing(self, tmp_path):
        assert port_in_use(
            make_context(tmp_path, output="OSError: [Errno 98] Address already in use")
        )

    def test_unrelated(self, tmp_path):
        assert port_in_use(make_context(tmp_path, output="ok")) is None


class TestMissingSystemDependency:
    @pytest.mark.parametrize(
        ("output", "package"),
        [
            ("Error: pg_config executable not found.", "libpq-dev"),
            ("fatal error: Python.h: No such file or directory", "python3-dev"),
            ("fatal error: openssl/ssl.h: No such file or directory", "libssl-dev"),
            ("error: command 'gcc' failed", "build-essential"),
            ("make: cmake: command not found", "build-essential"),
            ("gyp ERR! find Python", "build-essential"),
            ("fatal error: ffi.h: No such file", "libffi-dev"),
        ],
    )
    def test_known_signatures(self, tmp_path, output, package):
        diagnosis = missing_system_dependency(make_context(tmp_path, output=output))
        assert diagnosis and diagnosis.readme_fix and package in diagnosis.readme_fix

    def test_mentioning_openssl_in_passing_is_not_enough(self, tmp_path):
        assert missing_system_dependency(make_context(tmp_path, output="using openssl 3.0")) is None


class TestWrongWorkingDirectory:
    def test_finds_script_in_a_subdirectory(self, tmp_path):
        (tmp_path / "backend" / "scripts").mkdir(parents=True)
        (tmp_path / "backend" / "scripts" / "setup.sh").write_text("")
        diagnosis = wrong_working_directory(
            make_context(
                tmp_path,
                "sh scripts/setup.sh",
                output="sh: 0: cannot open scripts/setup.sh: No such file",
            )
        )
        assert diagnosis and diagnosis.readme_fix == "Add `cd backend` before this step."

    @pytest.mark.parametrize(
        "output",
        [
            "bash: ./run.sh: No such file or directory",
            "cat: run.sh: No such file or directory",
            "python: can't open file 'run.sh': [Errno 2] No such file or directory",
            "npm error enoent ENOENT: no such file or directory, open 'run.sh'",
        ],
    )
    def test_common_error_formats(self, tmp_path, output):
        (tmp_path / "app").mkdir()
        (tmp_path / "app" / "run.sh").write_text("")
        diagnosis = wrong_working_directory(make_context(tmp_path, output=output))
        assert diagnosis and "app" in diagnosis.explanation

    def test_nothing_found_means_no_guess(self, tmp_path):
        assert (
            wrong_working_directory(
                make_context(tmp_path, output="cat: ghost.txt: No such file or directory")
            )
            is None
        )

    def test_missing_env_file_is_left_to_the_environment_rule(self, tmp_path):
        (tmp_path / "app").mkdir()
        (tmp_path / "app" / ".env").write_text("")
        assert (
            wrong_working_directory(
                make_context(tmp_path, output="cat: .env: No such file or directory")
            )
            is None
        )

    def test_ambiguous_matches_are_not_guessed(self, tmp_path):
        for name in ("a", "b"):
            (tmp_path / name).mkdir()
            (tmp_path / name / "run.sh").write_text("")
        assert (
            wrong_working_directory(
                make_context(tmp_path, output="cat: run.sh: No such file or directory")
            )
            is None
        )

    def test_files_in_node_modules_are_ignored(self, tmp_path):
        (tmp_path / "node_modules" / "x").mkdir(parents=True)
        (tmp_path / "node_modules" / "x" / "run.sh").write_text("")
        assert (
            wrong_working_directory(
                make_context(tmp_path, output="cat: run.sh: No such file or directory")
            )
            is None
        )


class TestDependencyConflict:
    @pytest.mark.parametrize(
        "output",
        [
            "npm error code ERESOLVE",
            "ERROR: No matching distribution found for foo",
            "ResolutionImpossible",
        ],
    )
    def test_detected(self, tmp_path, output):
        assert dependency_conflict(make_context(tmp_path, output=output))

    def test_unrelated(self, tmp_path):
        assert dependency_conflict(make_context(tmp_path, output="fine")) is None


class TestStepOrder:
    def steps(self, *commands):
        return [Step(command, "Setup", number) for number, command in enumerate(commands, start=1)]

    def test_install_that_comes_later(self, tmp_path):
        steps = self.steps("npm start", "npm install")
        diagnosis = step_order(
            make_context(
                tmp_path, "npm start", "Error: Cannot find module 'express'", steps=steps, index=0
            )
        )
        assert diagnosis and "wrong order" in diagnosis.title

    def test_install_that_never_happens(self, tmp_path):
        steps = self.steps("npm start")
        diagnosis = step_order(
            make_context(tmp_path, "npm start", "sh: 1: vite: not found", steps=steps)
        )
        assert diagnosis and "never installed" in diagnosis.title

    def test_earlier_install_means_something_else_is_wrong(self, tmp_path):
        steps = self.steps("npm install", "npm start")
        assert (
            step_order(
                make_context(tmp_path, "npm start", "Cannot find module 'x'", steps=steps, index=1)
            )
            is None
        )

    def test_existing_node_modules_means_something_else_is_wrong(self, tmp_path):
        (tmp_path / "node_modules").mkdir()
        assert step_order(make_context(tmp_path, "npm start", "Cannot find module 'x'")) is None

    def test_python_imports(self, tmp_path):
        steps = self.steps("python app.py", "pip install -r requirements.txt")
        diagnosis = step_order(
            make_context(
                tmp_path,
                "python app.py",
                "ModuleNotFoundError: No module named 'flask'",
                steps=steps,
            )
        )
        assert diagnosis and "wrong order" in diagnosis.title

    def test_an_install_step_itself_is_not_blamed(self, tmp_path):
        assert step_order(make_context(tmp_path, "npm install", "Cannot find module 'x'")) is None


class TestDiagnose:
    def test_collects_every_applicable_rule(self, tmp_path):
        output = "EADDRINUSE :3000\nAPI_KEY is not set"
        titles = [d.title for d in diagnose(make_context(tmp_path, output=output))]
        assert "Port already in use" in titles
        assert "Environment variable API_KEY is not set" in titles

    def test_a_crashing_rule_never_hides_the_others(self, tmp_path, monkeypatch):
        def explode(context):
            raise RuntimeError("bug in a heuristic")

        monkeypatch.setattr(diagnose_module, "RULES", (explode, port_in_use))
        diagnoses = diagnose(make_context(tmp_path, output="EADDRINUSE"))
        assert [d.title for d in diagnoses] == ["Port already in use"]

    def test_no_match_gives_empty_list(self, tmp_path):
        assert diagnose(make_context(tmp_path, output="something unrelated")) == []


class TestTlsCertificateError:
    @pytest.mark.parametrize(
        "output",
        [
            "npm http fetch GET https://registry.npmjs.org/x failed with SELF_SIGNED_CERT_IN_CHAIN",
            "SSLError: CERTIFICATE_VERIFY_FAILED",
            "x509: certificate signed by unknown authority",
            "curl: (60) unable to get local issuer certificate",
        ],
    )
    def test_detected_and_blamed_on_the_network_not_the_readme(self, tmp_path, output):
        diagnosis = tls_certificate_error(make_context(tmp_path, output=output))
        assert diagnosis is not None
        assert diagnosis.readme_fix is None
        assert "NODE_EXTRA_CA_CERTS" in diagnosis.explanation

    def test_unrelated_output(self, tmp_path):
        assert tls_certificate_error(make_context(tmp_path, output="fine")) is None
