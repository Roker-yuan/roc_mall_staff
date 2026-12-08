from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path

import pytest


ROOT_DIR = Path(__file__).resolve().parents[2]
SCRIPTS_DIR = ROOT_DIR / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))


def _load_script(name: str):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS_DIR / f"{name}.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def test_supervisor_uses_platform_specific_executables() -> None:
    supervisor = _load_script("dev_supervisor")

    assert supervisor._backend_python("win32") == ROOT_DIR / "backend/.venv/Scripts/python.exe"
    assert supervisor._backend_python("linux") == ROOT_DIR / "backend/.venv/bin/python"
    assert supervisor._vite_executable("win32") == ROOT_DIR / "frontend-enterprise/node_modules/.bin/vite.cmd"
    assert supervisor._vite_executable("darwin") == ROOT_DIR / "frontend-enterprise/node_modules/.bin/vite"


def test_pid_alive_recognizes_current_process() -> None:
    process_utils = _load_script("process_utils")

    assert process_utils.pid_alive(os.getpid())


@pytest.mark.parametrize("single_port", ["1", "0"])
def test_dev_cli_falls_back_from_default_port(monkeypatch, tmp_path, single_port) -> None:
    port_variable = "APP_PORT" if single_port == "1" else "ENTERPRISE_PORT"
    for name in ("APP_PORT", "ENTERPRISE_PORT"):
        monkeypatch.setenv(name, "")
    monkeypatch.setenv("SINGLE_PORT", single_port)
    monkeypatch.setenv("BACKEND_PORT", "8000")
    monkeypatch.delenv("FORCE_PORTS", raising=False)
    monkeypatch.setenv("DETACH", "0")
    monkeypatch.delenv("ULTRARAG_PORT_RANGE_START", raising=False)
    monkeypatch.delenv("ULTRARAG_PORT_RANGE_END", raising=False)
    supervisor = _load_script("dev_supervisor")
    dev = _load_script("dev")
    monkeypatch.setattr(dev, "_load_supervisor", lambda: supervisor)
    monkeypatch.setattr(supervisor, "validate_prerequisites", lambda: None)
    monkeypatch.setattr(dev, "stop_services", lambda **_kwargs: None)
    monkeypatch.setattr(dev, "_build_frontend", lambda: None)
    monkeypatch.setattr(dev, "_port_available", lambda _host, port: port not in {9527, 9528})

    def reload_supervisor(_module):
        updated = _load_script("dev_supervisor")
        service = updated.build_services()[-1]
        assert service.command[service.command.index("--port") + 1] == "9529"
        assert service.health_url.startswith("http://127.0.0.1:9529/")
        updated.main = lambda: 0
        return updated

    monkeypatch.setattr(dev.importlib, "reload", reload_supervisor)
    assert getattr(supervisor, port_variable) == "9527"
    assert dev.command_up(detach_flag=False) == 0
    port_file = tmp_path / "app.port"
    port_file.write_text("9529\n", encoding="utf-8")
    monkeypatch.setattr(dev, "_app_port_file", lambda: port_file)
    monkeypatch.setenv(port_variable, "9527")
    dev._restore_runtime_port()
    assert os.environ[port_variable] == "9529"


def test_dev_cli_honors_packaged_app_port_range(monkeypatch) -> None:
    dev = _load_script("dev")
    monkeypatch.setenv("ULTRARAG_PORT_RANGE_START", "6200")
    monkeypatch.setenv("ULTRARAG_PORT_RANGE_END", "6202")
    monkeypatch.setattr(dev, "_port_available", lambda _host, port: port == 6202)

    assert dev._select_available_port("127.0.0.1", 6200) == 6202


def test_supervisor_does_not_restart_during_startup_grace(monkeypatch) -> None:
    supervisor = _load_script("dev_supervisor")

    class RunningProcess:
        def poll(self):
            return None

    service = supervisor.Service(name="app", cwd=ROOT_DIR, command=["unused"])
    service.health_url = "http://127.0.0.1:5173/api/health"
    service.process = RunningProcess()
    service.startup_deadline = 100.0
    monkeypatch.setattr(supervisor.time, "monotonic", lambda: 50.0)
    monkeypatch.setattr(service, "healthy", lambda: False)

    service.poll()

    assert service.unhealthy_count == 0
    assert service.restart_count == 0


def test_shell_wrappers_delegate_to_cross_platform_cli() -> None:
    for command in ("up", "down", "status"):
        script = (SCRIPTS_DIR / f"dev_{command}.sh").read_text(encoding="utf-8")
        assert '$ROOT_DIR/backend/.venv/bin/python' in script
        assert 'scripts/dev.py" ' + command in script


def test_powershell_wrappers_delegate_to_cross_platform_cli() -> None:
    for command in ("up", "down", "status"):
        script = (SCRIPTS_DIR / f"dev_{command}.ps1").read_text(encoding="utf-8")
        assert f'"$PSScriptRoot\\dev.ps1" {command}' in script


def test_powershell_launcher_accepts_newer_python_3_versions() -> None:
    script = (SCRIPTS_DIR / "dev.ps1").read_text(encoding="utf-8")

    assert 'Prefix = @("-3.11")' in script
    assert 'Prefix = @("-3")' in script
