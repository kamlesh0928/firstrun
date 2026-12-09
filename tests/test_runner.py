import os
import time
from pathlib import Path

import pytest

from firstrun.models import Classification, Status, Step
from firstrun.runner import (
    RunLimits,
    build_docker_command,
    build_environment,
    docker_image,
    run_step,
)
from firstrun.session import Session
from firstrun.workspace import Workspace

posix_only = pytest.mark.skipif(os.name == "nt", reason="native execution is POSIX-only")


@pytest.fixture
def workspace(tmp_path) -> Workspace:
    repo = tmp_path / "repo"
    home = tmp_path / "home"
    repo.mkdir()
    home.mkdir()
    return Workspace(root=tmp_path, repo=repo, home=home)


def run(workspace, command, *, kind=Classification.SAFE, timeout=10, long_timeout=1, session=None):
    step = Step(command, "Setup", 1, kind)
    return run_step(
        step,
        command,
        session=session or Session(workspace.repo),
        workspace=workspace,
        limits=RunLimits(timeout=timeout, long_running_timeout=long_timeout),
    )


class TestEnvironment:
    def test_home_is_the_private_directory(self, tmp_path):
        assert build_environment(tmp_path)["HOME"] == str(tmp_path)

    def test_secrets_are_not_inherited(self, tmp_path, monkeypatch):
        for name in ("AWS_SECRET_ACCESS_KEY", "GITHUB_TOKEN", "NPM_TOKEN", "MY_PASSWORD"):
            monkeypatch.setenv(name, "secret")
        assert not {"AWS_SECRET_ACCESS_KEY", "GITHUB_TOKEN", "NPM_TOKEN", "MY_PASSWORD"} & set(
            build_environment(tmp_path)
        )

    def test_path_and_proxies_are_inherited(self, tmp_path, monkeypatch):
        monkeypatch.setenv("HTTPS_PROXY", "http://proxy:3128")
        env = build_environment(tmp_path)
        assert env["HTTPS_PROXY"] == "http://proxy:3128"
        assert "PATH" in env

    def test_ca_bundle_variables_are_inherited_for_proxied_networks(self, tmp_path, monkeypatch):
        monkeypatch.setenv("NODE_EXTRA_CA_CERTS", "/etc/ssl/corp.pem")
        monkeypatch.setenv("REQUESTS_CA_BUNDLE", "/etc/ssl/corp.pem")
        env = build_environment(tmp_path)
        assert env["NODE_EXTRA_CA_CERTS"] == env["REQUESTS_CA_BUNDLE"] == "/etc/ssl/corp.pem"

    def test_explicitly_inherited_variables_are_passed(self, tmp_path, monkeypatch):
        monkeypatch.setenv("REGISTRY_MIRROR", "https://mirror.example")
        assert "REGISTRY_MIRROR" not in build_environment(tmp_path)
        assert build_environment(tmp_path, inherit=["REGISTRY_MIRROR"])["REGISTRY_MIRROR"] == (
            "https://mirror.example"
        )

    def test_extra_variables_are_added(self, tmp_path):
        assert build_environment(tmp_path, {"NODE_ENV": "test"})["NODE_ENV"] == "test"


@posix_only
class TestRunning:
    def test_success(self, workspace):
        result = run(workspace, "echo hello")
        assert result.status is Status.PASS
        assert result.stdout.strip() == "hello"

    def test_failure_captures_stderr(self, workspace):
        result = run(workspace, "echo boom >&2; exit 3")
        assert result.status is Status.FAIL
        assert "boom" in result.stderr

    def test_runs_in_the_session_directory(self, workspace):
        (workspace.repo / "sub").mkdir()
        session = Session(workspace.repo)
        session.apply("cd sub")
        assert run(workspace, "pwd", session=session).stdout.strip().endswith("sub")

    def test_session_variables_reach_the_process(self, workspace):
        session = Session(workspace.repo)
        session.apply("export GREETING=hi")
        assert run(workspace, "echo $GREETING", session=session).stdout.strip() == "hi"

    def test_process_sees_private_home_and_no_secrets(self, workspace, monkeypatch):
        monkeypatch.setenv("GITHUB_TOKEN", "leak")
        result = run(workspace, 'echo "$HOME|${GITHUB_TOKEN:-unset}"')
        assert result.stdout.strip() == f"{workspace.home}|unset"

    def test_stdin_is_closed_so_prompts_cannot_hang(self, workspace):
        started = time.monotonic()
        result = run(workspace, "read answer")
        assert time.monotonic() - started < 5
        assert result.status is Status.FAIL  # `read` sees EOF immediately

    def test_invalid_utf8_output_does_not_crash(self, workspace):
        result = run(workspace, r"printf '\xff\xfe broken'")
        assert result.status is Status.PASS
        assert "broken" in result.stdout

    def test_output_is_trimmed_to_the_end(self, workspace):
        result = run(workspace, "python3 -c \"print('x' * 10000 + 'THE-END')\"")
        assert len(result.stdout) <= 4000
        assert "THE-END" in result.stdout


@posix_only
class TestServerDetection:
    """`node server.js` is not recognisable as a server, but its output is."""

    def test_startup_banner_plus_still_running_is_a_pass(self, workspace):
        result = run(workspace, "echo 'Server listening on port 3000'; sleep 5", timeout=1)
        assert result.status is Status.PASS
        assert "looks like a server" in result.reason

    def test_silent_hang_is_still_a_timeout(self, workspace):
        assert run(workspace, "sleep 5", timeout=1).status is Status.TIMEOUT

    def test_unrelated_chatter_is_still_a_timeout(self, workspace):
        result = run(workspace, "echo 'processing files'; sleep 5", timeout=1)
        assert result.status is Status.TIMEOUT


@posix_only
class TestTimeouts:
    def test_slow_step_times_out(self, workspace):
        result = run(workspace, "sleep 5", timeout=1)
        assert result.status is Status.TIMEOUT
        assert "timed out" in result.reason

    def test_long_running_step_that_stays_alive_passes(self, workspace):
        result = run(workspace, "sleep 5", kind=Classification.LONG_RUNNING, long_timeout=1)
        assert result.status is Status.PASS
        assert "stayed alive" in result.reason

    def test_long_running_step_that_exits_cleanly_passes(self, workspace):
        result = run(workspace, "echo up", kind=Classification.LONG_RUNNING)
        assert result.status is Status.PASS
        assert "stayed alive" not in result.reason

    def test_long_running_step_that_crashes_fails(self, workspace):
        result = run(workspace, "echo crash >&2; exit 1", kind=Classification.LONG_RUNNING)
        assert result.status is Status.FAIL

    def test_no_orphan_processes_survive_a_timeout(self, workspace):
        pid_file = workspace.repo / "child.pid"
        # The background sleep is a grandchild of the shell: it must be killed too.
        run(workspace, f"sleep 60 & echo $! > {pid_file}; wait", timeout=1)

        pid = int(pid_file.read_text())
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return
            time.sleep(0.05)
        pytest.fail(f"child process {pid} is still running")


class TestDocker:
    def test_command_mounts_only_the_repo_and_runs_as_the_user(self, workspace):
        command = build_docker_command(
            "npm ci", image="node:20", container_name="c1", session=Session(workspace.repo)
        )
        assert command[:5] == ["docker", "run", "--rm", "--name", "c1"]
        assert command.count("-v") == 1
        assert f"{workspace.repo.resolve()}:/workspace" in command
        assert command[-5:] == [
            "sh",
            "-c",
            'if command -v bash >/dev/null 2>&1; then exec bash -c "$1"; else exec sh -c "$1"; fi',
            "firstrun",
            "npm ci",
        ]
        if hasattr(os, "getuid"):
            assert f"{os.getuid()}:{os.getgid()}" in command

    def test_working_directory_follows_cd(self, workspace):
        (workspace.repo / "app").mkdir()
        session = Session(workspace.repo)
        session.apply("cd app")
        command = build_docker_command("ls", image="x", container_name="c", session=session)
        assert command[command.index("-w") + 1] == "/workspace/app"

    def test_session_variables_become_env_flags(self, workspace):
        session = Session(workspace.repo, {"A": "1"})
        command = build_docker_command("ls", image="x", container_name="c", session=session)
        assert "A=1" in command

    def test_active_virtualenv_is_sourced_inside_the_container(self, workspace):
        activate = workspace.repo / ".venv" / "bin" / "activate"
        activate.parent.mkdir(parents=True)
        activate.write_text("")
        session = Session(workspace.repo)
        session.apply("source .venv/bin/activate")
        command = build_docker_command("pip list", image="x", container_name="c", session=session)
        assert command[-1] == ". /workspace/.venv/bin/activate && pip list"


class TestDockerImage:
    @pytest.mark.parametrize(
        ("files", "expected"),
        [
            ({"package.json": "{}"}, "node:20"),
            ({"package.json": "{}", ".nvmrc": "v18.19.0\n"}, "node:18"),
            ({"package.json": "{}", ".nvmrc": "lts/*"}, "node:20"),
            ({"pyproject.toml": ""}, "python:3.11"),
            ({"pyproject.toml": "", ".python-version": "3.12.1"}, "python:3.12"),
            ({"go.mod": "module x\n\ngo 1.21\n"}, "golang:1.21"),
            ({"Cargo.toml": ""}, "rust:1"),
            ({}, "ubuntu:24.04"),
        ],
    )
    def test_image_matches_project(self, tmp_path: Path, files, expected):
        for name, content in files.items():
            (tmp_path / name).write_text(content)
        assert docker_image(tmp_path) == expected
