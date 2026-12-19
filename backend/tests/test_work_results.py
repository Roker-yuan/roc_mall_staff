import pytest
from fastapi import HTTPException
from sqlmodel import SQLModel, Session, create_engine

from app.api.chat import list_results, save_result
from app.db.models import ChatSession, Message, Tenant, User


def test_results_follow_session_owner_and_preserve_message():
    engine = create_engine("sqlite://")
    SQLModel.metadata.create_all(engine)
    with Session(engine) as db:
        owner = User(id="u", username="one", tenant_id="a", password_hash="")
        other = User(id="v", username="two", tenant_id="a", password_hash="")
        db.add_all([Tenant(id="a", name="A"), owner, other,
                    ChatSession(id="s", tenant_id="a", user_id="u", title="周报"),
                    Message(id="m", tenant_id="a", session_id="s", role="assistant",
                            content="结果", metadata_json={"turn_id": "t"}),
                    Message(id="q", tenant_id="a", session_id="s", role="user", content="请求")])
        db.commit()
        for user, tenant, message in [(other, "a", "m"), (owner, "b", "m"), (owner, "a", "q")]:
            with pytest.raises(HTTPException):
                save_result(message, True, tenant, user, db)
        save_result("m", True, "a", owner, db)
        first = list_results("a", owner, db)
        assert len(first) == 1 and first[0]["detail"] == "结果"
        assert list_results("a", other, db) == []
        save_result("m", True, "a", owner, db)
        assert first == list_results("a", owner, db)
        save_result("m", False, "a", owner, db)
        assert list_results("a", owner, db) == []
        assert db.get(Message, "m").metadata_json == {"turn_id": "t"}
        assert db.get(Message, "m").content == "结果"
