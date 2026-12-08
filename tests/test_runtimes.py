import json

import pytest

from firstrun.runtimes import (
    Requirement,
    detect_runtime,
    installed_version,
    parse_version,
    required_version,
)


class TestParseVersion:
    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            ("v20.11.0", (20, 11, 0)),
            ("Python 3.12.1", (3, 12, 1)),
            ("go1.22", (1, 22)),
            ("none", None),
        ],
    )
    def test_parse(self, text, expected):
        assert parse_version(text) == expected


class TestRequirementMatching:
    def test_pinned_node_compares_major_only(self):
        requirement = Requirement("node", (20, 11, 0), True, ".nvmrc")
        assert requirement.is_met_by((20, 3, 1))
        assert not requirement.is_met_by((18, 19, 0))

    def test_pinned_python_compares_minor_too(self):
        requirement = Requirement("python", (3, 11), True, ".python-version")
        assert requirement.is_met_by((3, 11, 9))
        assert not requirement.is_met_by((3, 12, 0))

    def test_minimum_is_a_lower_bound(self):
        requirement = Requirement("node", (18, 0, 0), False, "package.json")
        assert requirement.is_met_by((22, 1, 0))
        assert not requirement.is_met_by((16, 20, 0))

    def test_describe_marks_minimums(self):
        assert Requirement("node", (20,), True, "x").describe() == "Node 20"
        assert Requirement("python", (3, 10), False, "x").describe() == "Python 3.10+"


class TestRequiredVersion:
    def test_nvmrc(self, tmp_path):
        (tmp_path / ".nvmrc").write_text("v20.11.0\n")
        requirement = required_version(tmp_path, "node")
        assert requirement and requirement.version == (20, 11, 0) and requirement.pinned

    def test_nvmrc_alias_without_a_number_is_ignored(self, tmp_path):
        (tmp_path / ".nvmrc").write_text("lts/*\n")
        assert required_version(tmp_path, "node") is None

    def test_package_json_engines_use_the_lowest_version(self, tmp_path):
        (tmp_path / "package.json").write_text(json.dumps({"engines": {"node": "^18.17 || >=20"}}))
        requirement = required_version(tmp_path, "node")
        assert requirement and requirement.version == (18, 17) and not requirement.pinned

    def test_pinned_file_beats_engines(self, tmp_path):
        (tmp_path / ".nvmrc").write_text("20")
        (tmp_path / "package.json").write_text(json.dumps({"engines": {"node": ">=16"}}))
        assert required_version(tmp_path, "node").version == (20,)

    def test_requires_python(self, tmp_path):
        (tmp_path / "pyproject.toml").write_text('[project]\nrequires-python = ">=3.10,<3.13"\n')
        assert required_version(tmp_path, "python").version == (3, 10)

    def test_poetry_python_dependency(self, tmp_path):
        (tmp_path / "pyproject.toml").write_text('[tool.poetry.dependencies]\npython = "^3.9"\n')
        assert required_version(tmp_path, "python").version == (3, 9)

    def test_go_mod(self, tmp_path):
        (tmp_path / "go.mod").write_text("module example.com/x\n\ngo 1.22\n")
        assert required_version(tmp_path, "go").version == (1, 22)

    def test_malformed_manifests_do_not_raise(self, tmp_path):
        (tmp_path / "package.json").write_text("{not json")
        (tmp_path / "pyproject.toml").write_text("not = [toml")
        assert required_version(tmp_path, "node") is None
        assert required_version(tmp_path, "python") is None

    def test_unknown_runtime(self, tmp_path):
        assert required_version(tmp_path, "cobol") is None


class TestDetectRuntime:
    @pytest.mark.parametrize(
        ("marker", "runtime"),
        [
            ("package.json", "node"),
            ("requirements.txt", "python"),
            ("go.mod", "go"),
            ("Cargo.toml", "rust"),
        ],
    )
    def test_detect(self, tmp_path, marker, runtime):
        (tmp_path / marker).write_text("")
        assert detect_runtime(tmp_path) == runtime

    def test_nothing_recognisable(self, tmp_path):
        assert detect_runtime(tmp_path) is None


def test_installed_version_of_python_is_found():
    assert installed_version("python") is not None


def test_installed_version_of_unknown_runtime_is_none():
    assert installed_version("cobol") is None
