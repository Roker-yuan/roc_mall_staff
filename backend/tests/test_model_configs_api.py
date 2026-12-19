from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor

from fastapi import HTTPException
from sqlalchemy import text
from sqlmodel import Session, SQLModel, create_engine

from app.api.model_configs import (
    _verification_probe_tokens,
    create_model_config,
    delete_model_config,
    set_default_model_config,
    update_model_config,
)
from app.api.model_configs import (
    test_model_config as run_model_config_test,
)
from app.db.models import AgentModelBinding, ModelConfig, Tenant, User
from app.llm.schemas import ModelConfigCreateRequest, ModelConfigUpdateRequest
from app.security.encryption import encrypt_secret


def _db(tmp_path) -> Session:
    engine = create_engine(f"sqlite:///{tmp_path / 'model-api.db'}")
    SQLModel.metadata.create_all(engine)
    db = Session(engine)
    db.add(Tenant(id="tenant_a", name="Tenant A"))
    db.commit()
    return db


def _admin() -> User:
    return User(
        id="user_admin",
        tenant_id="tenant_a",
        username="admin",
        role="admin",
        password_hash="unused",
    )


def test_delete_model_config_removes_credential_row_and_keeps_other_models(tmp_path):
    with _db(tmp_path) as db:
        row = ModelConfig(tenant_id="tenant_a", name="Old", model="old", api_key_encrypted=encrypt_secret("secret"))
        other = ModelConfig(tenant_id="tenant_a", name="Keep", model="keep", api_key_encrypted=encrypt_secret("other"))
        db.add(row); db.add(other); db.commit()
        row_id, other_id = row.id, other.id
        assert delete_model_config(row_id, "tenant_a", db, _admin()).status_code == 204
        assert db.get(ModelConfig, row_id) is None
        assert db.get(ModelConfig, other_id) is not None


def test_delete_model_config_enforces_tenant_admin_and_usage_guards(tmp_path):
    with _db(tmp_path) as db:
        row = ModelConfig(tenant_id="tenant_a", name="Used", model="used", api_key_encrypted=encrypt_secret("secret"), is_default=True)
        db.add(row); db.commit()
        for tenant, user, expected in [
            ("tenant_a", _admin().model_copy(update={"role": "member"}), 403),
            ("other_tenant", _admin(), 403),
            ("tenant_a", _admin(), 409),
        ]:
            try:
                delete_model_config(row.id, tenant, db, user)
                assert False, "Deletion must be rejected"
            except HTTPException as exc:
                assert exc.status_code == expected
        row.is_default = False
        row.verification_attempt_status = "verifying"
        db.add(row); db.commit()
        try:
            delete_model_config(row.id, "tenant_a", db, _admin())
            assert False
        except HTTPException as exc:
            assert exc.detail == "MODEL_CONFIG_VERIFYING"
        row.verification_attempt_status = "idle"
        db.add(row)
        db.add(AgentModelBinding(tenant_id="tenant_a", agent_id="agent-a", model_config_id=row.id))
        db.commit()
        try:
            delete_model_config(row.id, "tenant_a", db, _admin())
            assert False
        except HTTPException as exc:
            assert exc.detail == "MODEL_CONFIG_IN_USE"
        assert db.get(ModelConfig, row.id) is not None


def test_delete_endpoint_returns_empty_204_and_is_not_repeatable(tmp_path):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.api.model_configs import router
    from app.db import get_session
    from app.security.auth import get_current_user

    with _db(tmp_path) as db:
        row = ModelConfig(tenant_id="tenant_a", name="Delete", model="old", api_key_encrypted=encrypt_secret("secret"))
        db.add(row); db.commit()
        app = FastAPI()
        app.include_router(router)
        app.dependency_overrides[get_session] = lambda: db
        app.dependency_overrides[get_current_user] = _admin
        client = TestClient(app)
        url = f"/api/enterprise/model-configs/{row.id}?tenant_id=tenant_a"
        response = client.delete(url)
        assert response.status_code == 204
        assert response.content == b""
        assert client.delete(url).status_code == 404


def test_new_model_config_is_never_enabled_or_default(tmp_path) -> None:
    with _db(tmp_path) as db:
        created = create_model_config(
            ModelConfigCreateRequest(
                tenant_id="tenant_a",
                name="Chat",
                api_protocol="openai_chat_completions",
                api_key="secret",
                model="model-a",
                enabled=True,
                is_default=True,
            ),
            db=db,
            current_user=_admin(),
        )

        assert created.enabled is False
        assert created.is_default is False
        assert created.trust_status == "unverified"


def test_gemini_model_config_can_be_created(tmp_path) -> None:
    with _db(tmp_path) as db:
        created = create_model_config(
            ModelConfigCreateRequest(
                tenant_id="tenant_a",
                name="Gemini",
                api_protocol="gemini_generate_content",
                base_url="https://llm-center.modelbest.cn/llm",
                api_key="secret",
                model="gemini-2.5-flash",
            ),
            db=db,
            current_user=_admin(),
        )

        assert created.api_protocol == "gemini_generate_content"
        assert created.enabled is False
        assert created.is_default is False
        assert created.protocol_options == {}


def test_gemini_verification_reserves_tokens_for_visible_output() -> None:
    from app.llm.model_protocols import ModelApiProtocol

    assert _verification_probe_tokens(
        ModelApiProtocol.GEMINI_GENERATE_CONTENT, "stream", 32
    ) == 128
    assert _verification_probe_tokens(
        ModelApiProtocol.OPENAI_CHAT_COMPLETIONS, "stream", 32
    ) == 32


def test_security_change_invalidates_and_disables_legacy_config(tmp_path) -> None:
    with _db(tmp_path) as db:
        row = ModelConfig(
            id="model_a",
            tenant_id="tenant_a",
            name="Chat",
            api_key_encrypted=encrypt_secret("secret"),
            model="model-a",
            trust_status="legacy_trusted",
            enabled=True,
            is_default=True,
        )
        db.add(row)
        db.commit()

        updated = update_model_config(
            "model_a",
            ModelConfigUpdateRequest(tenant_id="tenant_a", model="model-b"),
            db=db,
            current_user=_admin(),
        )

        assert updated.enabled is False
        assert updated.is_default is False
        assert updated.trust_status == "unverified"
        assert updated.security_revision == 2


def test_disabling_default_clears_default_in_same_update(tmp_path) -> None:
    with _db(tmp_path) as db:
        db.add(
            ModelConfig(
                id="model_a",
                tenant_id="tenant_a",
                name="Chat",
                api_key_encrypted=encrypt_secret("secret"),
                model="model-a",
                trust_status="legacy_trusted",
                enabled=True,
                is_default=True,
            )
        )
        db.commit()

        updated = update_model_config(
            "model_a",
            ModelConfigUpdateRequest(tenant_id="tenant_a", enabled=False),
            db=db,
            current_user=_admin(),
        )

        assert updated.enabled is False
        assert updated.is_default is False


def test_unverified_config_cannot_become_default(tmp_path) -> None:
    with _db(tmp_path) as db:
        db.add(
            ModelConfig(
                id="model_a",
                tenant_id="tenant_a",
                name="Chat",
                api_key_encrypted=encrypt_secret("secret"),
                model="model-a",
                trust_status="unverified",
                enabled=False,
            )
        )
        db.commit()

        try:
            set_default_model_config("model_a", tenant_id="tenant_a", db=db)
        except HTTPException as exc:
            assert exc.status_code == 409
            assert exc.detail == "MODEL_CONFIG_VERIFICATION_REQUIRED"
        else:
            raise AssertionError("unverified config unexpectedly became default")


def test_switching_default_clears_existing_row_before_setting_new(tmp_path) -> None:
    with _db(tmp_path) as db:
        db.exec(
            text(
                "CREATE UNIQUE INDEX uq_model_configs_tenant_default "
                "ON model_configs(tenant_id) WHERE is_default = 1"
            )
        )
        db.add_all(
            [
                ModelConfig(
                    id="z_previous",
                    tenant_id="tenant_a",
                    name="Previous",
                    api_key_encrypted=encrypt_secret("secret"),
                    model="model-previous",
                    trust_status="legacy_trusted",
                    enabled=True,
                    is_default=True,
                ),
                ModelConfig(
                    id="a_next",
                    tenant_id="tenant_a",
                    name="Next",
                    api_key_encrypted=encrypt_secret("secret"),
                    model="model-next",
                    trust_status="legacy_trusted",
                    enabled=True,
                    is_default=False,
                ),
            ]
        )
        db.commit()

        result = set_default_model_config("a_next", tenant_id="tenant_a", db=db)

        previous = db.get(ModelConfig, "z_previous")
        assert previous is not None and previous.is_default is False
        assert result.is_default is True


def test_read_returns_only_current_protocol_options(tmp_path) -> None:
    from app.api.model_configs import model_config_read

    row = ModelConfig(
        id="model_a",
        tenant_id="tenant_a",
        name="Chat",
        api_key_encrypted=encrypt_secret("secret"),
        model="model-a",
        protocol_options_json={
            "openai_chat_completions": {"thinking": {"type": "disabled"}},
            "anthropic_messages": {},
        },
    )

    assert model_config_read(row).protocol_options == {
        "thinking": {"type": "disabled"}
    }


def test_verification_runs_bounded_text_stream_and_json_probes(tmp_path, monkeypatch) -> None:
    calls = []

    class FakeClient:
        def __init__(self, config) -> None:  # noqa: ANN001
            calls.append(("init", config.max_output_tokens, config.timeout_seconds))

        def generate_text(self, _prompt, _payload):  # noqa: ANN001
            calls.append(("text",))
            return "ok"

        def generate_text_stream(self, _prompt, _payload):  # noqa: ANN001
            calls.append(("stream",))
            yield "ok"

        def generate_json(self, _prompt, _payload):  # noqa: ANN001
            calls.append(("json",))
            return {"ok": True}

    monkeypatch.setattr("app.api.model_configs.LLMClient", FakeClient)
    with _db(tmp_path) as db:
        db.add(
            ModelConfig(
                id="model_a",
                tenant_id="tenant_a",
                name="Chat",
                api_key_encrypted=encrypt_secret("secret"),
                model="model-a",
                trust_status="unverified",
                enabled=False,
            )
        )
        db.commit()

        result = run_model_config_test("model_a", tenant_id="tenant_a", db=db)

        assert result.success is True
        assert [item.id for item in result.capabilities] == ["text", "stream", "json"]
        assert calls == [
            ("init", 32, 25.0),
            ("text",),
            ("init", 32, 25.0),
            ("stream",),
            ("init", 128, 35.0),
            ("json",),
        ]


def test_initial_verification_can_atomically_activate_first_model(tmp_path, monkeypatch) -> None:
    _install_passing_verification_client(monkeypatch)
    with _db(tmp_path) as db:
        db.add(
            ModelConfig(
                id="model_a",
                tenant_id="tenant_a",
                name="Chat",
                api_key_encrypted=encrypt_secret("secret"),
                model="model-a",
                trust_status="unverified",
                enabled=False,
                is_default=False,
            )
        )
        db.commit()

        result = run_model_config_test(
            "model_a",
            tenant_id="tenant_a",
            activate_if_initial=True,
            db=db,
        )

        row = db.get(ModelConfig, "model_a")
        assert result.success is True
        assert result.activated is True
        assert row is not None
        assert row.trust_status == "verified"
        assert row.enabled is True
        assert row.is_default is True
        assert result.model is not None
        assert result.model.id == "model_a"
        assert result.model.enabled is True
        assert result.model.is_default is True


def test_retesting_disabled_verified_model_does_not_reenable_it(tmp_path, monkeypatch) -> None:
    _install_passing_verification_client(monkeypatch)
    with _db(tmp_path) as db:
        db.add(
            ModelConfig(
                id="model_a",
                tenant_id="tenant_a",
                name="Chat",
                api_key_encrypted=encrypt_secret("secret"),
                model="model-a",
                trust_status="unverified",
                enabled=False,
                is_default=False,
            )
        )
        db.commit()
        first = run_model_config_test("model_a", tenant_id="tenant_a", db=db)
        assert first.success is True

        result = run_model_config_test(
            "model_a",
            tenant_id="tenant_a",
            activate_if_initial=True,
            db=db,
        )

        row = db.get(ModelConfig, "model_a")
        assert result.success is True
        assert result.activated is False
        assert row is not None
        assert row.enabled is False
        assert row.is_default is False


def test_verification_does_not_replace_or_clear_existing_default(tmp_path, monkeypatch) -> None:
    _install_passing_verification_client(monkeypatch)
    with _db(tmp_path) as db:
        db.add_all(
            [
                ModelConfig(
                    id="model_default",
                    tenant_id="tenant_a",
                    name="Default",
                    api_key_encrypted=encrypt_secret("secret"),
                    model="model-default",
                    trust_status="legacy_trusted",
                    enabled=True,
                    is_default=True,
                ),
                ModelConfig(
                    id="model_new",
                    tenant_id="tenant_a",
                    name="New",
                    api_key_encrypted=encrypt_secret("secret"),
                    model="model-new",
                    trust_status="unverified",
                    enabled=False,
                    is_default=False,
                ),
            ]
        )
        db.commit()

        new_result = run_model_config_test(
            "model_new",
            tenant_id="tenant_a",
            activate_if_initial=True,
            db=db,
        )
        default_result = run_model_config_test(
            "model_default",
            tenant_id="tenant_a",
            activate_if_initial=True,
            db=db,
        )

        default_row = db.get(ModelConfig, "model_default")
        new_row = db.get(ModelConfig, "model_new")
        assert new_result.activated is False
        assert default_result.activated is False
        assert default_row is not None
        assert default_row.enabled is True
        assert default_row.is_default is True
        assert new_row is not None
        assert new_row.enabled is False
        assert new_row.is_default is False


def test_concurrent_initial_verification_activates_only_one_default(tmp_path, monkeypatch) -> None:
    _install_passing_verification_client(monkeypatch)
    engine = create_engine(
        f"sqlite:///{tmp_path / 'concurrent-model-api.db'}",
        connect_args={"check_same_thread": False, "timeout": 30},
    )
    SQLModel.metadata.create_all(engine)
    with engine.begin() as conn:
        conn.execute(
            text(
                "CREATE UNIQUE INDEX uq_model_configs_tenant_default "
                "ON model_configs(tenant_id) WHERE is_default = 1"
            )
        )
    with Session(engine) as db:
        db.add(Tenant(id="tenant_a", name="Tenant A"))
        for model_id in ("model_a", "model_b"):
            db.add(
                ModelConfig(
                    id=model_id,
                    tenant_id="tenant_a",
                    name=model_id,
                    api_key_encrypted=encrypt_secret("secret"),
                    model=model_id,
                    trust_status="unverified",
                    enabled=False,
                    is_default=False,
                )
            )
        db.commit()

    from app.api import model_configs

    real_has_available_model = model_configs._has_available_model
    first_check_barrier = threading.Barrier(2)
    second_check_barrier = threading.Barrier(2)
    thread_state = threading.local()

    def synchronized_has_available_model(db, tenant_id):  # noqa: ANN001
        check_count = getattr(thread_state, "check_count", 0) + 1
        thread_state.check_count = check_count
        if check_count == 1:
            result = real_has_available_model(db, tenant_id)
            db.rollback()
            first_check_barrier.wait(timeout=10)
            return result
        if check_count == 2:
            second_check_barrier.wait(timeout=10)
            return False
        return real_has_available_model(db, tenant_id)

    monkeypatch.setattr(model_configs, "_has_available_model", synchronized_has_available_model)

    def verify(model_id: str):
        with Session(engine) as db:
            return run_model_config_test(
                model_id,
                tenant_id="tenant_a",
                activate_if_initial=True,
                db=db,
            )

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(verify, ("model_a", "model_b")))

    with Session(engine) as db:
        rows = [db.get(ModelConfig, model_id) for model_id in ("model_a", "model_b")]
        assert all(row is not None and row.trust_status == "verified" for row in rows)
        assert sum(bool(row and row.enabled) for row in rows) == 1
        assert sum(bool(row and row.is_default) for row in rows) == 1
    assert sorted(result.activated for result in results) == [False, True]


def _install_passing_verification_client(monkeypatch) -> None:
    class PassingClient:
        def __init__(self, _config) -> None:  # noqa: ANN001
            pass

        def generate_text(self, _prompt, _payload):  # noqa: ANN001
            return "ok"

        def generate_text_stream(self, _prompt, _payload):  # noqa: ANN001
            yield "ok"

        def generate_json(self, _prompt, _payload):  # noqa: ANN001
            return {"ok": True}

    monkeypatch.setattr("app.api.model_configs.LLMClient", PassingClient)


def test_relay_refresh_is_scoped_and_never_saved(tmp_path, monkeypatch):
    import secrets
    from types import SimpleNamespace
    import pytest
    from app.api.model_configs import sync_relay
    from app.licensing import relay
    from app.llm.model_config_resolver import resolve_model_config_for_runtime
    from app.security.encryption import decrypt_secret

    _install_passing_verification_client(monkeypatch)
    raw = {"provider": "CUSTOM", "model": "model-a", "endpoint": "https://relay.example/v1",
           "token": secrets.token_hex(20)}
    binding = SimpleNamespace(device_id="123", cloud_tenant_id="42", device_name="test")
    client = SimpleNamespace(request=lambda *args: dict(raw))
    monkeypatch.setattr(relay.service, "authenticated", lambda db, tenant: (client, binding))
    monkeypatch.setattr(relay, "fingerprint", lambda: "a" * 64)
    with _db(tmp_path) as db:
        item = sync_relay("tenant_a", db)
        assert item.id == sync_relay("tenant_a", db).id
        assert not item.enabled and raw["token"] not in item.model_dump_json()
        assert db.get(ModelConfig, item.id).api_key_encrypted == ""
        with pytest.raises(HTTPException):
            resolve_model_config_for_runtime(db, "tenant_a", item.id)
        result = run_model_config_test(item.id, tenant_id="tenant_a", activate_if_initial=True, db=db)
        assert result.success and result.activated
        raw["token"] = secrets.token_hex(20)
        cfg = resolve_model_config_for_runtime(db, "tenant_a", item.id)
        assert decrypt_secret(cfg.api_key_encrypted) == raw["token"]
        assert db.get(ModelConfig, item.id).api_key_encrypted == ""
        with pytest.raises(HTTPException):
            resolve_model_config_for_runtime(db, "tenant_b", item.id)
        for key, value in [("endpoint", "https://other.example/v1"), ("model", "model-b"),
                           ("endpoint", "http://insecure.example/v1")]:
            original = raw[key]
            raw[key] = value
            with pytest.raises(HTTPException):
                resolve_model_config_for_runtime(db, "tenant_a", item.id)
            raw[key] = original
        binding.cloud_tenant_id = "43"
        with pytest.raises(HTTPException):
            resolve_model_config_for_runtime(db, "tenant_a", item.id)


def test_relay_compatible_endpoints_use_scoped_bearer_without_redirects(monkeypatch):
    import json
    import secrets
    import httpx
    from app.llm import LLMClient

    secret = secrets.token_hex(24)
    calls = []

    def send(client, request, **kwargs):
        assert not client.follow_redirects
        assert request.headers.get("Authorization") == "Bearer " + secret
        assert json.loads(request.content)["model"] == "example"
        calls.append(str(request.url))
        return httpx.Response(200, request=request, json={
            "id": "test", "object": "chat.completion", "created": 1, "model": "example",
            "choices": [{"index": 0, "message": {"role": "assistant", "content": "ok"},
                         "finish_reason": "stop"}],
        })

    monkeypatch.setattr(httpx.Client, "send", send)
    for domain in ("lanyiapi.com", "api.sharesai.xyz", "api.openai-proxy.org", "gateway.example"):
        url = f"https://{domain}/v1"
        row = ModelConfig(id="relay_test", tenant_id="tenant_a", name="relay", model="example",
                          base_url=url, api_key_encrypted=encrypt_secret(secret))
        client = LLMClient(row)
        try:
            assert client.generate_text("test", "ping") == "ok"
            assert calls[-1] == url + "/chat/completions"
        finally:
            client.client.close()
    assert len(calls) == 4
