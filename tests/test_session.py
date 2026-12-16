import pytest

from firstrun.session import Session, strip_checkout_prefix

from .helpers import symlink_or_skip


@pytest.fixture
def repo(tmp_path):
    (tmp_path / "backend" / "api").mkdir(parents=True)
    return tmp_path


class TestChangeDirectory:
    def test_cd_into_a_subdirectory_persists(self, repo):
        session = Session(repo)
        assert session.apply("cd backend") is not None
        assert session.cwd == (repo / "backend").resolve()
        assert session.depth == 1

    def test_relative_cd_builds_on_the_current_directory(self, repo):
        session = Session(repo)
        session.apply("cd backend")
        session.apply("cd api")
        assert session.depth == 2
        session.apply("cd ..")
        assert session.depth == 1

    def test_cd_outside_the_repo_is_refused(self, repo):
        session = Session(repo)
        assert session.apply("cd ..") is None
        assert session.cwd == repo.resolve()

    def test_cd_to_a_missing_directory_is_left_for_the_shell_to_fail(self, repo):
        assert Session(repo).apply("cd nowhere") is None

    def test_cd_into_a_clone_directory_is_a_no_op_after_a_skipped_clone(self, repo):
        session = Session(repo)
        session.remember_checkout("myproject")
        assert "already inside" in (session.apply("cd myproject") or "")
        assert session.depth == 0

    def test_symlink_pointing_outside_the_repo_is_refused(self, repo, tmp_path_factory):
        outside = tmp_path_factory.mktemp("outside")
        symlink_or_skip(repo / "escape", outside)
        assert Session(repo).apply("cd escape") is None


class TestVariables:
    def test_export_is_remembered(self, repo):
        session = Session(repo)
        session.apply("export API_URL=http://localhost:3000 DEBUG=1")
        assert session.env == {"API_URL": "http://localhost:3000", "DEBUG": "1"}

    def test_bare_assignment_is_remembered(self, repo):
        session = Session(repo)
        session.apply("PORT=8080")
        assert session.env["PORT"] == "8080"

    def test_dynamic_values_are_left_to_the_shell(self, repo):
        session = Session(repo)
        assert session.apply("export HASH=$(git rev-parse HEAD)") is None
        assert session.env == {}

    def test_chained_commands_are_not_handled_here(self, repo):
        assert Session(repo).apply("export A=1 && npm ci") is None

    @pytest.mark.parametrize("command", ["PORT=3001 npm start", "DEBUG=1 NODE_ENV=dev npm test"])
    def test_a_command_with_a_variable_prefix_is_a_command_not_an_assignment(self, repo, command):
        # Regression: these used to be swallowed as "set PORT" and never executed.
        session = Session(repo)
        assert session.apply(command) is None
        assert session.env == {}

    def test_several_bare_assignments_are_all_remembered(self, repo):
        session = Session(repo)
        assert session.apply("A=1 B=2") is not None
        assert session.env == {"A": "1", "B": "2"}

    def test_base_environment_from_config_is_included(self, repo):
        assert Session(repo, {"NODE_ENV": "test"}).env == {"NODE_ENV": "test"}


class TestVirtualenv:
    def make_venv(self, repo):
        activate = repo / ".venv" / "bin" / "activate"
        activate.parent.mkdir(parents=True)
        activate.write_text("")
        return activate

    def test_activation_marks_the_session_isolated(self, repo):
        self.make_venv(repo)
        session = Session(repo)
        assert not session.isolated
        assert session.apply("source .venv/bin/activate") is not None
        assert session.isolated

    def test_environment_puts_the_venv_first_on_path(self, repo):
        self.make_venv(repo)
        session = Session(repo)
        session.apply(". .venv/bin/activate")
        env = session.environment({"PATH": "/usr/bin"})
        assert env["PATH"].startswith(str(repo.resolve() / ".venv" / "bin"))
        assert env["VIRTUAL_ENV"] == str(repo.resolve() / ".venv")

    def test_missing_activate_script_is_left_for_the_shell_to_fail(self, repo):
        assert Session(repo).apply("source .venv/bin/activate") is None

    def test_deactivate(self, repo):
        self.make_venv(repo)
        session = Session(repo)
        session.apply("source .venv/bin/activate")
        session.apply("deactivate")
        assert not session.isolated


class TestStripCheckoutPrefix:
    @pytest.mark.parametrize(
        ("command", "directory", "remainder"),
        [
            ("git clone https://github.com/acme/widget.git", "widget", ""),
            ("git clone https://github.com/acme/widget", "widget", ""),
            ("git clone git@github.com:acme/widget.git", "widget", ""),
            ("git clone https://github.com/acme/widget.git site", "site", ""),
            ("git clone --depth 1 -b main https://github.com/acme/widget.git", "widget", ""),
            ("git clone https://x/acme/widget.git && cd widget", "widget", ""),
            ("git clone https://x/acme/widget.git && cd widget && npm ci", "widget", "npm ci"),
            ("git clone https://x/acme/widget.git && npm ci", "widget", "npm ci"),
        ],
    )
    def test_recognised_forms(self, command, directory, remainder):
        split = strip_checkout_prefix(command)
        assert split is not None
        assert (split.directory, split.remainder) == (directory, remainder)

    @pytest.mark.parametrize(
        "command",
        ["npm install", "git pull", "git clone https://x/a/b.git && cd elsewhere"],
    )
    def test_other_commands_are_left_alone(self, command):
        assert strip_checkout_prefix(command) is None


class TestRecordSuccess:
    """State changes hidden inside a chained command that ran in a real shell."""

    def make_venv(self, repo):
        activate = repo / ".venv" / "bin" / "activate"
        activate.parent.mkdir(parents=True)
        activate.write_text("")

    def test_activation_at_the_end_of_a_chain_is_remembered(self, repo):
        # The exact README line that exposed the bug: create a venv, then activate it.
        self.make_venv(repo)  # by now the shell has created it
        session = Session(repo)
        session.record_success("python -m venv .venv && source .venv/bin/activate")
        assert session.isolated
        assert session.virtualenv == repo.resolve() / ".venv"

    def test_cd_inside_a_chain_is_remembered(self, repo):
        session = Session(repo)
        session.record_success("cd backend && npm install")
        assert session.cwd == (repo / "backend").resolve()

    def test_successive_cds_in_one_chain_build_on_each_other(self, repo):
        session = Session(repo)
        session.record_success("cd backend && cd api && make")
        assert session.depth == 2

    def test_export_inside_a_chain_is_remembered(self, repo):
        session = Session(repo)
        session.record_success("export MODE=ci && npm test")
        assert session.env == {"MODE": "ci"}

    def test_semicolons_chain_like_ampersands(self, repo):
        session = Session(repo)
        session.record_success("cd backend; make")
        assert session.depth == 1

    def test_a_subshell_does_not_leak_its_cd(self, repo):
        session = Session(repo)
        session.record_success("(cd backend && make)")
        assert session.depth == 0

    @pytest.mark.parametrize(
        "command",
        [
            "cd backend || exit 1",  # which side ran is unknowable from the outside
            "cd backend | cat",
            "cd backend && make > build.log",
            "cd backend && make\nnpm test",
            "cd 'backend && make",  # unbalanced quote
        ],
    )
    def test_anything_beyond_a_plain_chain_is_ignored(self, repo, command):
        session = Session(repo)
        session.record_success(command)
        assert session.depth == 0

    def test_a_lone_command_is_left_to_apply(self, repo):
        session = Session(repo)
        session.record_success("cd backend")
        assert session.depth == 0

    def test_a_directory_that_does_not_exist_is_not_entered(self, repo):
        session = Session(repo)
        session.record_success("cd nowhere && make")
        assert session.cwd == repo.resolve()

    def test_directory_changes_cannot_escape_the_repository(self, repo):
        session = Session(repo)
        session.record_success("cd .. && make")
        assert session.cwd == repo.resolve()
