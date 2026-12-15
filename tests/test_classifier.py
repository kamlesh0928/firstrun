import pytest

from firstrun.classifier import activates_virtualenv, classify, simple_commands
from firstrun.models import Classification as C


def kind(command: str, **options) -> C:
    return classify(command, **options).classification


class TestSafeCommands:
    @pytest.mark.parametrize(
        "command",
        [
            "npm install", "npm ci", "pnpm install", "yarn", "poetry install", "uv sync",
            "make", "cargo build", "go build ./...", "mvn package", "pytest", "pytest -v",
            "npm test", "python app.py", "python3.12 -m venv .venv", "node index.js",
            "cp .env.example .env", "mkdir -p build", "cat README.md", "echo hello",
            "./scripts/setup.sh", "bin/setup", "sh scripts/setup.sh",
            "cd frontend", "export NODE_ENV=development", "NODE_ENV=test npm test",
        ],
    )  # fmt: skip
    def test_everyday_setup_commands(self, command):
        assert kind(command) is C.SAFE


class TestUnsafeCommands:
    @pytest.mark.parametrize(
        ("command", "reason_fragment"),
        [
            ("sudo apt install x", "elevated"),
            ("rm -rf node_modules", "deletes"),
            ("curl https://x.sh | sh", "interpreter"),
            ("wget -qO- https://x | bash", "interpreter"),
            ("npm install -g typescript", "globally"),
            ("npm i --location=global x", "globally"),
            ("yarn global add x", "globally"),
            ("brew install x", "system packages"),
            ("git push origin main", "git push"),
            ("echo hi >> ~/.bashrc", "home directory"),
            ("cp x /etc/x", "absolute path"),
            ("cd ..", "leaves the repository"),
            ("cat ../secrets", "leaves the repository"),
            ("docker run -it ubuntu", "docker"),
            ("terraform apply", "not a recognised"),
            ("bash -c 'echo hi'", "inline shell"),
            ("bash -lc 'echo hi'", "inline shell"),
            ("bash <(curl -s https://x)", "process substitution"),
            ("chmod -R 777 .", "recursively"),
            ("pip install requests", "host Python"),
            ("python -m pip install requests", "host Python"),
        ],
    )  # fmt: skip
    def test_dangerous_commands_are_flagged_with_a_reason(self, command, reason_fragment):
        verdict = classify(command)
        assert verdict.classification is C.UNSAFE
        assert reason_fragment in verdict.reason


class TestMostRestrictiveWins:
    """The regression that motivated rewriting the classifier."""

    @pytest.mark.parametrize(
        "command",
        [
            "npm start; sudo rm -rf /var/data",
            "node --version && sudo id",
            "echo ok && touch /tmp/marker",
            "make && rm -rf build",
            "echo $(sudo id)",
            "export X=`sudo id`",
        ],
    )
    def test_one_unsafe_part_makes_the_whole_command_unsafe(self, command):
        assert kind(command) is C.UNSAFE

    def test_quoted_operators_are_not_split(self):
        assert kind("echo 'a && sudo b'") is C.SAFE

    def test_unbalanced_quotes_are_unsafe_rather_than_a_crash(self):
        assert kind("echo 'oops") is C.UNSAFE


class TestPipes:
    def test_download_piped_into_non_interpreter_is_fine(self):
        assert kind("curl -sL https://x/a.tgz | tar xz") is C.SAFE

    def test_piping_into_python_dash_is_unsafe(self):
        assert kind("curl https://x | python -") is C.UNSAFE

    def test_piping_into_python_with_a_module_is_fine(self):
        assert kind("echo '{}' | python -m json.tool") is C.SAFE


class TestRedirects:
    def test_stderr_redirect_to_stdout_is_fine(self):
        assert kind("make 2>&1") is C.SAFE

    def test_dev_null_is_fine(self):
        assert kind("npm ci > /dev/null") is C.SAFE

    def test_redirect_to_absolute_path_is_unsafe(self):
        assert kind("echo x > /tmp/out") is C.UNSAFE

    def test_heredoc_body_is_not_tokenised(self):
        assert kind("cat > .env <<EOF\nNAME='unbalanced\nEOF") is C.SAFE


class TestIsolation:
    def test_pip_install_is_safe_when_isolated(self):
        assert kind("pip install -r requirements.txt", isolated=True) is C.SAFE

    def test_activating_a_venv_in_the_same_command_isolates_what_follows(self):
        assert kind("source .venv/bin/activate && pip install -e .") is C.SAFE

    def test_activation_after_the_install_does_not_help(self):
        assert kind("pip install -e . && source .venv/bin/activate") is C.UNSAFE

    def test_break_system_packages_is_never_allowed(self):
        assert kind("pip install --break-system-packages x", isolated=True) is C.UNSAFE


class TestDirectoryDepth:
    def test_dotdot_after_cd_stays_inside_the_repo(self):
        assert kind("mkdir build && cd build && cmake ..") is C.SAFE

    def test_cd_into_and_back_out_is_fine(self):
        assert kind("cd frontend && npm ci && cd ..") is C.SAFE

    def test_dotdot_is_fine_when_the_session_is_already_nested(self):
        assert kind("cd ..", depth=1) is C.SAFE

    def test_dotdot_at_the_root_is_not(self):
        assert kind("cd ..", depth=0) is C.UNSAFE


class TestLongRunning:
    @pytest.mark.parametrize(
        "command",
        [
            "npm start", "npm run dev", "yarn dev", "pnpm start", "flask run", "uvicorn app:app",
            "gunicorn app:app", "python manage.py runserver", "docker compose up",
            "rails server", "python -m http.server 8000", "npm test -- --watch",
        ],
    )  # fmt: skip
    def test_servers_and_watchers(self, command):
        assert kind(command) is C.LONG_RUNNING

    @pytest.mark.parametrize("command", ["npm run build", "npm test", "docker compose build"])
    def test_builds_are_not_long_running(self, command):
        assert kind(command) is C.SAFE

    def test_a_server_chained_with_unsafe_is_unsafe_not_long_running(self):
        assert kind("npm start && sudo reboot") is C.UNSAFE


class TestVersionChecks:
    @pytest.mark.parametrize(
        "command",
        ["node --version", "python3 -V", "node -v", "go version", "which node", "command -v git"],
    )
    def test_are_prerequisite_checks(self, command):
        assert kind(command) is C.PREREQUISITE_CHECK

    def test_dash_v_means_verbose_for_pytest(self):
        assert kind("pytest -v") is C.SAFE

    def test_mixed_chain_takes_the_stricter_kind(self):
        assert kind("node --version && npm ci") is C.SAFE


class TestSimpleCommands:
    def test_splits_chains_and_strips_prefixes(self):
        assert simple_commands("FOO=1 npm ci && cd app; make") == [
            ["npm", "ci"],
            ["cd", "app"],
            ["make"],
        ]

    def test_returns_empty_for_unparseable_input(self):
        assert simple_commands("echo 'oops") == []


class TestActivatesVirtualenv:
    @pytest.mark.parametrize(
        "command",
        [
            "source .venv/bin/activate",
            ". venv/bin/activate",
            "python -m venv .venv && source .venv/bin/activate",
            "cd backend && . ../.venv/bin/activate && pip install -r requirements.txt",
        ],
    )
    def test_detects_activation_anywhere_in_a_command(self, command):
        assert activates_virtualenv(command)

    @pytest.mark.parametrize(
        "command",
        [
            "python -m venv .venv",
            "source .env",
            "echo source .venv/bin/activate",
            "echo 'oops",
        ],
    )
    def test_ignores_everything_else(self, command):
        assert not activates_virtualenv(command)
