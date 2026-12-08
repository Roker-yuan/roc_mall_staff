import desktop_launcher


def test_frozen_safe_main_calls_freeze_support_before_main(monkeypatch) -> None:
    import multiprocessing

    calls: list[str] = []
    monkeypatch.setattr(multiprocessing, "freeze_support", lambda: calls.append("freeze"))
    monkeypatch.setattr(desktop_launcher, "main", lambda: calls.append("main") or 7)

    assert desktop_launcher.run_frozen_safe_main() == 7
    assert calls == ["freeze", "main"]


def _clear_port_env(monkeypatch) -> None:
    monkeypatch.delenv("ULTRARAG_PORT", raising=False)
    monkeypatch.delenv("ULTRARAG_PORT_RANGE_START", raising=False)
    monkeypatch.delenv("ULTRARAG_PORT_RANGE_END", raising=False)


def test_build_server_config_defaults(monkeypatch) -> None:
    monkeypatch.delenv("ULTRARAG_HOST", raising=False)
    _clear_port_env(monkeypatch)
    monkeypatch.setattr(desktop_launcher, "port_in_use", lambda _host, _port: False)
    cfg = desktop_launcher.build_server_config()
    assert cfg["host"] == "127.0.0.1"
    assert cfg["port"] == 9826
    assert cfg["app"] == "single_port_app:app"


def test_build_server_config_env_override(monkeypatch) -> None:
    _clear_port_env(monkeypatch)
    monkeypatch.setenv("ULTRARAG_PORT", "6000")
    monkeypatch.setattr(desktop_launcher, "port_in_use", lambda _host, _port: False)
    cfg = desktop_launcher.build_server_config()
    assert cfg["port"] == 6000


def test_build_server_config_uses_next_port_in_range(monkeypatch) -> None:
    _clear_port_env(monkeypatch)
    monkeypatch.setattr(desktop_launcher, "port_in_use", lambda _host, port: port in {9826, 9827})
    cfg = desktop_launcher.build_server_config()
    assert cfg["port"] == 9828


def test_build_server_config_honors_custom_port_range(monkeypatch) -> None:
    _clear_port_env(monkeypatch)
    monkeypatch.setenv("ULTRARAG_PORT_RANGE_START", "6200")
    monkeypatch.setenv("ULTRARAG_PORT_RANGE_END", "6202")
    monkeypatch.setattr(desktop_launcher, "port_in_use", lambda _host, port: port in {6200, 6201})
    cfg = desktop_launcher.build_server_config()
    assert cfg["port"] == 6202


def test_explicit_port_is_tried_before_range(monkeypatch) -> None:
    _clear_port_env(monkeypatch)
    monkeypatch.setenv("ULTRARAG_PORT", "7000")
    monkeypatch.setenv("ULTRARAG_PORT_RANGE_START", "5173")
    monkeypatch.setenv("ULTRARAG_PORT_RANGE_END", "5174")
    checked_ports = []

    def fake_port_in_use(_host, port):
        checked_ports.append(port)
        return port == 7000

    monkeypatch.setattr(desktop_launcher, "port_in_use", fake_port_in_use)
    cfg = desktop_launcher.build_server_config()
    assert checked_ports == [7000, 5173]
    assert cfg["port"] == 5173


def test_port_in_use_false_for_unused_port() -> None:
    assert desktop_launcher.port_in_use("127.0.0.1", 59999) is False


def test_health_requires_staffdeck_marker(monkeypatch) -> None:
    class FakeResponse:
        def __init__(self, payload: bytes):
            self.payload = payload

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self) -> bytes:
            return self.payload

    def fake_urlopen(url, timeout):
        assert url == "http://127.0.0.1:5173/api/health"
        assert timeout == 1
        return FakeResponse(b'{"status":"ok","app":"StaffDeck"}')

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    assert desktop_launcher._health_ok("http://127.0.0.1:5173") is True


def test_health_rejects_other_local_service(monkeypatch) -> None:
    class FakeResponse:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self) -> bytes:
            return b'{"status":"ok"}'

    monkeypatch.setattr("urllib.request.urlopen", lambda *_args, **_kwargs: FakeResponse())
    assert desktop_launcher._health_ok("http://127.0.0.1:5175") is False


def test_preload_server_app_imports_reference_on_calling_thread(monkeypatch) -> None:
    app = object()

    class FakeModule:
        pass

    module = FakeModule()
    module.app = app
    monkeypatch.setattr(desktop_launcher.importlib, "import_module", lambda name: module)
    cfg = {"app": "single_port_app:app"}

    desktop_launcher.preload_server_app(cfg)

    assert cfg["app"] is app


def test_windows_desktop_app_only_used_for_frozen_windows(monkeypatch) -> None:
    monkeypatch.delenv("STAFFDECK_HEADLESS", raising=False)
    monkeypatch.setattr(desktop_launcher.sys, "platform", "win32")
    monkeypatch.delattr(desktop_launcher.sys, "frozen", raising=False)
    assert desktop_launcher._use_windows_desktop_app() is False

    monkeypatch.setattr(desktop_launcher.sys, "frozen", True, raising=False)
    assert desktop_launcher._use_windows_desktop_app() is True


def test_windows_desktop_app_disabled_in_headless_mode(monkeypatch) -> None:
    monkeypatch.setattr(desktop_launcher.sys, "platform", "win32")
    monkeypatch.setattr(desktop_launcher.sys, "frozen", True, raising=False)
    monkeypatch.setenv("STAFFDECK_HEADLESS", "1")
    assert desktop_launcher._use_windows_desktop_app() is False


def test_windows_desktop_never_attaches_to_existing_web_instance(monkeypatch) -> None:
    monkeypatch.setattr(desktop_launcher.sys, "platform", "win32")
    monkeypatch.setattr(desktop_launcher.sys, "frozen", True, raising=False)
    monkeypatch.delenv("STAFFDECK_HEADLESS", raising=False)
    monkeypatch.setattr(desktop_launcher, "_redirect_logs_when_frozen", lambda: None)
    monkeypatch.setattr(desktop_launcher, "_launch_windows_desktop", lambda: 0)

    def unexpected_web_discovery(_host):
        raise AssertionError("The desktop must start its own backend")

    monkeypatch.setattr(desktop_launcher, "_find_existing_app_url", unexpected_web_discovery)
    assert desktop_launcher.main([]) == 0


def test_packaged_macos_opens_a_native_window_even_if_a_web_instance_exists(monkeypatch) -> None:
    monkeypatch.setattr(desktop_launcher.sys, "platform", "darwin")
    monkeypatch.setattr(desktop_launcher.sys, "frozen", True, raising=False)
    monkeypatch.delenv("STAFFDECK_HEADLESS", raising=False)
    monkeypatch.setenv("ULTRARAG_HOST", "0.0.0.0")
    monkeypatch.setattr(desktop_launcher, "_redirect_logs_when_frozen", lambda: None)
    monkeypatch.setattr(desktop_launcher, "_acquire_macos_instance_lock", lambda: True)
    monkeypatch.setattr(desktop_launcher, "find_available_port", lambda _host: 5174)
    monkeypatch.setattr(desktop_launcher, "apply_runtime_env", lambda _cfg: None)
    monkeypatch.setattr(desktop_launcher, "preload_server_app", lambda _cfg: None)
    calls = []
    monkeypatch.setattr(desktop_launcher, "_find_existing_app_url", lambda _host: "http://127.0.0.1:5173")
    monkeypatch.setattr(desktop_launcher, "_open_browser", lambda url: calls.append(("browser", url)))
    monkeypatch.setattr(desktop_launcher, "_run_macos_dock_app", lambda _cfg, url: calls.append(("window", url)) or 0)
    assert desktop_launcher.main([]) == 0
    assert calls == [("window", "http://127.0.0.1:5174")]


def test_reopening_packaged_macos_activates_the_existing_window(monkeypatch) -> None:
    monkeypatch.setattr(desktop_launcher.sys, "platform", "darwin")
    monkeypatch.setattr(desktop_launcher.sys, "frozen", True, raising=False)
    monkeypatch.delenv("STAFFDECK_HEADLESS", raising=False)
    monkeypatch.setattr(desktop_launcher, "_redirect_logs_when_frozen", lambda: None)
    monkeypatch.setattr(desktop_launcher, "_acquire_macos_instance_lock", lambda: False)
    calls = []
    monkeypatch.setattr(desktop_launcher, "_activate_macos_instance", lambda: calls.append("existing window"))
    monkeypatch.setattr(desktop_launcher, "_open_browser", lambda _url: calls.append("browser"))
    assert desktop_launcher.main([]) == 0
    assert calls == ["existing window"]


def test_macos_web_view_accepts_only_its_own_origin_and_local_blob_downloads() -> None:
    matches = desktop_launcher._macos_desktop_origin_matches
    origin = "http://127.0.0.1:5174"
    assert matches(origin + "/chat/", origin)
    assert not matches("http://127.0.0.1:5173/chat/", origin)
    assert not matches("https://example.com/", origin)
    assert not matches("http://someone@127.0.0.1:5174/chat/", origin)
    assert not matches("http://127.0.0.1:bad/chat/", origin)
    assert not matches("blob:" + origin + "/file", origin)
    assert matches("blob:" + origin + "/file", origin, download=True)


def test_frozen_server_disables_api_access_logging(monkeypatch) -> None:
    import uvicorn

    calls = []
    monkeypatch.setattr(desktop_launcher.sys, "frozen", True, raising=False)
    monkeypatch.setattr(uvicorn, "run", lambda *args, **kwargs: calls.append((args, kwargs)))

    desktop_launcher._serve({"app": "single_port_app:app", "host": "127.0.0.1", "port": 5173})

    assert calls[0][1]["access_log"] is False
    assert calls[0][1]["log_config"] is None
