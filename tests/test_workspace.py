import subprocess

import pytest

from firstrun.errors import FirstrunError
from firstrun.workspace import create_workspace, is_remote

from .helpers import symlink_or_skip


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "project"
    (root / "src" / "build").mkdir(parents=True)  # a real package that happens to be named "build"
    (root / "src" / "build" / "tool.py").write_text("x = 1")
    (root / "build").mkdir()  # top-level build output
    (root / "build" / "out.txt").write_text("artifact")
    (root / "node_modules" / "dep").mkdir(parents=True)
    (root / ".git").mkdir()
    (root / "README.md").write_text("# demo")
    return root


class TestIsRemote:
    @pytest.mark.parametrize(
        "target",
        [
            "https://github.com/a/b",
            "http://x/y",
            "ssh://git@x/y",
            "git@github.com:a/b.git",
            "file:///tmp/r",
        ],
    )
    def test_urls(self, target):
        assert is_remote(target)

    @pytest.mark.parametrize("target", [".", "../repo", "/abs/path", "relative/dir"])
    def test_paths(self, target):
        assert not is_remote(target)


class TestLocalCopy:
    def test_copy_keeps_source_and_drops_junk(self, project):
        workspace = create_workspace(str(project))
        try:
            assert (workspace.repo / "README.md").exists()
            assert (workspace.repo / "src" / "build" / "tool.py").exists()
            assert not (workspace.repo / "build").exists()
            assert not (workspace.repo / "node_modules").exists()
            assert not (workspace.repo / ".git").exists()
        finally:
            workspace.cleanup()

    def test_original_is_never_modified(self, project):
        workspace = create_workspace(str(project))
        (workspace.repo / "README.md").write_text("changed")
        workspace.cleanup()
        assert (project / "README.md").read_text() == "# demo"

    def test_home_is_outside_the_repo(self, project):
        workspace = create_workspace(str(project))
        try:
            assert workspace.home.is_dir()
            assert workspace.repo not in workspace.home.parents
        finally:
            workspace.cleanup()

    def test_symlinks_are_copied_as_links_not_followed(self, project, tmp_path):
        outside = tmp_path / "outside.txt"
        outside.write_text("secret")
        symlink_or_skip(project / "link.txt", outside)
        workspace = create_workspace(str(project))
        try:
            assert (workspace.repo / "link.txt").is_symlink()
        finally:
            workspace.cleanup()

    def test_cleanup_removes_everything(self, project):
        workspace = create_workspace(str(project))
        workspace.cleanup()
        assert not workspace.root.exists()

    def test_missing_directory_is_a_friendly_error(self, tmp_path):
        with pytest.raises(FirstrunError, match="does not exist"):
            create_workspace(str(tmp_path / "nope"))


class TestClone:
    def test_clones_a_repository(self, project, tmp_path):
        origin = tmp_path / "origin"
        origin.mkdir()
        (origin / "README.md").write_text("# cloned")
        for command in (
            ["git", "init", "-q"],
            ["git", "add", "."],
            ["git", "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "init"],
        ):
            subprocess.run(command, cwd=origin, check=True, capture_output=True)

        workspace = create_workspace(f"file://{origin}")
        try:
            assert (workspace.repo / "README.md").read_text() == "# cloned"
        finally:
            workspace.cleanup()

    def test_failed_clone_reports_git_error_and_cleans_up(self, tmp_path, monkeypatch):
        created = []
        real_mkdtemp = __import__("tempfile").mkdtemp
        monkeypatch.setattr(
            "firstrun.workspace.tempfile.mkdtemp",
            lambda **kw: created.append(real_mkdtemp(**kw)) or created[-1],
        )
        with pytest.raises(FirstrunError, match="Could not clone"):
            create_workspace(f"file://{tmp_path}/does-not-exist")
        assert created
        assert not __import__("os").path.exists(created[0])
