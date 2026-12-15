"""Reading the packages a project declares in its manifest files."""

import json

import pytest

from firstrun.dependencies import declaring_manifest, normalise


class TestNormalise:
    @pytest.mark.parametrize(
        ("raw", "expected"),
        [("Pytest", "pytest"), ("pre_commit", "pre-commit"), ("Zope.Interface", "zope-interface")],
    )
    def test_follows_pip_naming_rules(self, raw, expected):
        assert normalise(raw) == expected


class TestPyproject:
    def write(self, repo, body):
        (repo / "pyproject.toml").write_text(body)

    def test_optional_dependencies_are_found(self, tmp_path):
        self.write(tmp_path, '[project.optional-dependencies]\ndev = ["pytest>=8", "ruff"]\n')
        assert declaring_manifest(tmp_path, "pytest") == "pyproject.toml"
        assert declaring_manifest(tmp_path, "ruff") == "pyproject.toml"

    def test_runtime_dependencies_are_found(self, tmp_path):
        self.write(
            tmp_path, "[project]\ndependencies = [\"Flask[async]>=3 ; python_version>'3.8'\"]\n"
        )
        assert declaring_manifest(tmp_path, "flask") == "pyproject.toml"

    def test_dependency_groups_are_found_and_include_tables_are_ignored(self, tmp_path):
        self.write(
            tmp_path, '[dependency-groups]\ntest = ["pytest"]\nall = [{include-group = "test"}]\n'
        )
        assert declaring_manifest(tmp_path, "pytest") == "pyproject.toml"

    def test_poetry_tables_are_found(self, tmp_path):
        self.write(
            tmp_path,
            '[tool.poetry.dependencies]\npython = "^3.11"\n'
            '[tool.poetry.group.dev.dependencies]\nblack = "*"\n',
        )
        assert declaring_manifest(tmp_path, "black") == "pyproject.toml"

    def test_executable_name_maps_to_its_package(self, tmp_path):
        self.write(tmp_path, '[project.optional-dependencies]\ndocs = ["sphinx"]\n')
        assert declaring_manifest(tmp_path, "sphinx-build") == "pyproject.toml"

    def test_malformed_file_is_ignored(self, tmp_path):
        self.write(tmp_path, "this is [not valid toml")
        assert declaring_manifest(tmp_path, "pytest") is None


class TestRequirementsFiles:
    def test_any_requirements_file_counts_and_is_named(self, tmp_path):
        (tmp_path / "requirements-dev.txt").write_text("# tools\n-r base.txt\npytest==8.0\n")
        assert declaring_manifest(tmp_path, "pytest") == "requirements-dev.txt"

    def test_comments_and_options_are_not_package_names(self, tmp_path):
        (tmp_path / "requirements.txt").write_text("# pytest\n--index-url https://example.com\n")
        assert declaring_manifest(tmp_path, "pytest") is None


class TestPackageJson:
    def test_dependency_sections_are_all_read(self, tmp_path):
        manifest = {
            "dependencies": {"express": "4"},
            "devDependencies": {"vitest": "2"},
            "optionalDependencies": {"fsevents": "2"},
        }
        (tmp_path / "package.json").write_text(json.dumps(manifest))
        for tool in ("express", "vitest", "fsevents"):
            assert declaring_manifest(tmp_path, tool) == "package.json"

    def test_typescript_compiler_maps_to_typescript(self, tmp_path):
        (tmp_path / "package.json").write_text(json.dumps({"devDependencies": {"typescript": "5"}}))
        assert declaring_manifest(tmp_path, "tsc") == "package.json"

    @pytest.mark.parametrize("content", ["{broken", "[]", '"text"'])
    def test_unusable_manifest_is_ignored(self, tmp_path, content):
        (tmp_path / "package.json").write_text(content)
        assert declaring_manifest(tmp_path, "express") is None


def test_project_without_manifests_declares_nothing(tmp_path):
    assert declaring_manifest(tmp_path, "pytest") is None
