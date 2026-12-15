from copy import deepcopy
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from types import SimpleNamespace

import pytest

import yaml

from deploy.runtime import address_toward, idle_configuration

# The deploy launchers are bash scripts for the Ventuno and Linux desktops; they are not ported to Windows.
posix_only = pytest.mark.skipif(sys.platform == "win32", reason="bash launcher; not ported to Windows")


def test_runtime_config_changes_only_default_mode():
    source = {
        "robot_controller": {"ros__parameters": {"default_mode": "object_follow", "tuning": 2}},
        "puppypi_driver": {"ros__parameters": {"rosbridge_host": "192.0.2.1", "cmd_timeout_sec": 0.5}},
        "object_detector": {"ros__parameters": {"depth_enabled": True}},
    }
    expected = deepcopy(source)
    expected["robot_controller"]["ros__parameters"]["default_mode"] = "idle"
    assert idle_configuration(yaml.safe_dump(source)) == expected
    assert source["robot_controller"]["ros__parameters"]["default_mode"] == "object_follow"


@posix_only
@pytest.mark.parametrize("script,module", [
    ("board_up.sh", "board.mcp_server"),
    ("runtime_up.sh", "deploy.runtime"),
])
def test_launchers_use_active_python_without_local_venv(tmp_path, script, module):
    bridge = tmp_path / "bridge"
    scripts = bridge / "deploy" / "scripts"
    scripts.mkdir(parents=True)
    source = Path(__file__).resolve().parents[1] / "deploy" / "scripts" / script
    launcher = scripts / script
    launcher.write_text(source.read_text())
    launcher.chmod(source.stat().st_mode)
    bin_dir = tmp_path / "active-environment" / "bin"
    bin_dir.mkdir(parents=True)
    python = bin_dir / "python"
    python.write_text(
        f"#!{sys.executable}\n"
        "import json, os, sys\n"
        "print(json.dumps({'args': sys.argv[1:], 'cwd': os.getcwd(), "
        "'bytecode': os.environ.get('PYTHONDONTWRITEBYTECODE')}))\n"
    )
    python.chmod(0o755)
    env = dict(os.environ, PATH=str(bin_dir) + os.pathsep + os.environ["PATH"])
    env.pop("EDGE_AI_LABS_ROOT", None)
    completed = subprocess.run(
        [str(launcher)], cwd=tmp_path, env=env,
        check=True, capture_output=True, text=True,
    )
    actual = json.loads(completed.stdout)
    assert actual == {"args": ["-m", module], "cwd": str(bridge), "bytecode": "1"}
    assert not (bridge / ".venv").exists()


@posix_only
def test_deploy_scripts_are_executable():
    scripts = sorted((Path(__file__).resolve().parents[1] / "deploy" / "scripts").glob("*.sh"))
    assert scripts
    for script in scripts:
        assert os.access(script, os.X_OK), f"{script.name} is not executable"


@pytest.mark.parametrize("override", [False, True])
def test_runtime_finds_reference_without_modifying_it(tmp_path, monkeypatch, override):
    from deploy import runtime

    bridge = tmp_path / "solutions/agentic_robotics_mcp"
    bridge.mkdir(parents=True)
    labs = tmp_path / "custom-labs" if override else tmp_path
    config_path = labs / "applications/robotics/puppypi/ros/src/puppypi_driver/config/puppypi.yaml"
    config_path.parent.mkdir(parents=True)
    source = "robot_controller:\n  ros__parameters:\n    default_mode: object_follow\n"
    config_path.write_text(source)
    monkeypatch.setattr(runtime, "__file__", str(bridge / "deploy/runtime.py"))
    monkeypatch.delenv("EDGE_AI_LABS_ROOT", raising=False)
    if override:
        monkeypatch.setenv("EDGE_AI_LABS_ROOT", str(labs))
    launched = []

    def popen(command, **kwargs):
        generated = Path(command[-1].removeprefix("params_file:="))
        launched.append(yaml.safe_load(generated.read_text()))
        assert not any(arg.startswith("debug_stream_port:=") for arg in command)
        return SimpleNamespace(wait=lambda: 0, poll=lambda: 0)

    monkeypatch.setattr(runtime.subprocess, "Popen", popen)
    with pytest.raises(SystemExit) as exit_info:
        runtime.main([])
    assert exit_info.value.code == 0
    assert launched[0]["robot_controller"]["ros__parameters"]["default_mode"] == "idle"
    assert config_path.read_text() == source
    assert list((bridge / ".runtime").iterdir()) == []


@pytest.mark.parametrize("argv, expected", [
    ([], None),
    (["--stream"], "debug_stream_port:=8090"),
    (["--stream", "9000"], "debug_stream_port:=9000"),
])
def test_runtime_stream_flag(tmp_path, monkeypatch, argv, expected):
    from deploy import runtime

    bridge = tmp_path / "solutions/agentic_robotics_mcp"
    bridge.mkdir(parents=True)
    config_path = tmp_path / "applications/robotics/puppypi/ros/src/puppypi_driver/config/puppypi.yaml"
    config_path.parent.mkdir(parents=True)
    config_path.write_text("robot_controller:\n  ros__parameters:\n    default_mode: object_follow\n")
    monkeypatch.setattr(runtime, "__file__", str(bridge / "deploy/runtime.py"))
    monkeypatch.delenv("EDGE_AI_LABS_ROOT", raising=False)
    commands = []

    def popen(command, **kwargs):
        commands.append(command)
        return SimpleNamespace(wait=lambda: 0, poll=lambda: 0)

    monkeypatch.setattr(runtime.subprocess, "Popen", popen)
    with pytest.raises(SystemExit):
        runtime.main(argv)
    streams = [arg for arg in commands[0] if arg.startswith("debug_stream_port:=")]
    assert streams == ([expected] if expected else [])
    assert commands[0][-1].startswith("params_file:=")


def test_address_toward_picks_the_routing_interface():
    assert address_toward("127.0.0.1") == "127.0.0.1"
    assert address_toward("") is None
    assert address_toward(None) is None
    assert address_toward("not a host") is None


def test_runtime_stream_prints_address_toward_the_pi(tmp_path, monkeypatch, capsys):
    from deploy import runtime

    bridge = tmp_path / "solutions/agentic_robotics_mcp"
    bridge.mkdir(parents=True)
    config_path = tmp_path / "applications/robotics/puppypi/ros/src/puppypi_driver/config/puppypi.yaml"
    config_path.parent.mkdir(parents=True)
    config_path.write_text("robot_controller:\n  ros__parameters:\n    default_mode: object_follow\n"
                           "puppypi_driver:\n  ros__parameters:\n    rosbridge_host: 127.0.0.1\n")
    monkeypatch.setattr(runtime, "__file__", str(bridge / "deploy/runtime.py"))
    monkeypatch.delenv("EDGE_AI_LABS_ROOT", raising=False)
    monkeypatch.setattr(runtime.subprocess, "Popen",
                        lambda command, **kwargs: SimpleNamespace(wait=lambda: 0, poll=lambda: 0))
    with pytest.raises(SystemExit):
        runtime.main(["--stream"])
    assert "Debug stream: http://127.0.0.1:8090/" in capsys.readouterr().out


LLAMA_LAUNCHER = Path(__file__).resolve().parents[1] / "deploy" / "scripts" / "llama_server.sh"


def stub_llama_server(directory):
    """A fake llama-server that reports where it ran from and what it was given."""
    directory.mkdir(parents=True, exist_ok=True)
    stub = directory / "llama-server"
    stub.write_text(f"#!{sys.executable}\nimport json, sys\n"
                    "print(json.dumps({'server': sys.argv[0], 'args': sys.argv[1:]}))\n")
    stub.chmod(0o755)
    return stub


def run_llama_launcher(tmp_path, path_dirs=(), **env_overrides):
    # PATH holds only bash and the given stubs, so a real llama-server can never leak in.
    shell = tmp_path / "shell"
    if not shell.exists():
        shell.mkdir()
        (shell / "bash").symlink_to(shutil.which("bash"))
    env = {"HOME": str(tmp_path), "PATH": os.pathsep.join([*map(str, path_dirs), str(shell)]),
           "LLAMA_CPP": str(tmp_path / "no-checkout-here"), **env_overrides}
    return subprocess.run([str(LLAMA_LAUNCHER), "--extra"], env=env, capture_output=True, text=True)


@posix_only
def test_llama_launcher_falls_back_to_a_llama_server_on_path(tmp_path):
    stub = stub_llama_server(tmp_path / "installed" / "bin")
    completed = run_llama_launcher(tmp_path, [stub.parent])
    assert completed.returncode == 0, completed.stderr
    launched = json.loads(completed.stdout)
    assert launched["server"] == str(stub)
    args = launched["args"]
    assert "--jinja" in args and args[args.index("--reasoning") + 1] == "off"
    # The machine's build decides GPU placement unless the user pins it.
    assert args[args.index("-ngl") + 1] == "auto"
    assert args[args.index("--host") + 1] == "127.0.0.1" and args[-1] == "--extra"


@posix_only
def test_llama_launcher_prefers_explicit_server_then_checkout(tmp_path):
    on_path = stub_llama_server(tmp_path / "installed" / "bin")
    checkout = tmp_path / "llama.cpp"
    built = stub_llama_server(checkout / "build" / "bin")
    explicit = stub_llama_server(tmp_path / "explicit")

    completed = run_llama_launcher(tmp_path, [on_path.parent], LLAMA_CPP=str(checkout))
    assert json.loads(completed.stdout)["server"] == str(built)

    completed = run_llama_launcher(tmp_path, [on_path.parent], LLAMA_CPP=str(checkout),
                                   LLAMA_SERVER=str(explicit), LLAMA_NGL="0")
    launched = json.loads(completed.stdout)
    assert launched["server"] == str(explicit)
    assert launched["args"][launched["args"].index("-ngl") + 1] == "0"


@posix_only
def test_llama_launcher_explains_where_it_looked(tmp_path):
    completed = run_llama_launcher(tmp_path)
    assert completed.returncode == 1
    for hint in ("LLAMA_SERVER", "LLAMA_CPP", "PATH"):
        assert hint in completed.stderr
