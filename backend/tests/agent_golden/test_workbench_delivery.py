from agent_golden.harness import GoldenHarness, TENANT_ID
from agent_golden.scripted_dependencies import ScriptedLLMPlan


def test_stream_report_save_continue_remove(tmp_path, monkeypatch):
    """Run the workbench HTTP lifecycle against isolated data and a scripted model."""
    chunks = ("实收 8100 元，成本 7580 元。", "预估利润 520 元，利润率 6.42%。")
    harness = GoldenHarness(
        tmp_path / "desk.sqlite3", monkeypatch,
        ScriptedLLMPlan(reply="".join(chunks), stream_chunks=chunks),
    )
    try:
        first = harness.post_stream(harness.turn_payload(
            "根据实收 8100 元和成本 7580 元测算利润。", client_turn_id="turn_desk_first",
        ))
        assert first.status_code == 200 and first.session_id
        history = harness.history(first.session_id)
        reply = next(row for row in history if row["role"] == "assistant")
        assert reply["content"] == "".join(chunks)
        result = f"/api/chat/messages/{reply['id']}/result"
        params = {"tenant_id": TENANT_ID}

        def listed():
            response = harness.client.get("/api/chat/results", headers=harness.headers, params=params)
            assert response.status_code == 200
            return response.json()

        assert listed() == []
        for _ in range(2):
            saved = harness.client.put(result, headers=harness.headers, params={**params, "saved": True})
            assert saved.status_code == 200 and saved.json()["saved"]
        rows = listed()
        assert len(rows) == 1 and rows[0]["session"] == first.session_id
        assert rows[0]["detail"] == reply["content"]
        second = harness.post_stream(harness.turn_payload(
            "请复核上述利润率。", client_turn_id="turn_desk_second", session_id=rows[0]["session"],
        ))
        assert second.status_code == 200 and second.session_id == first.session_id
        removed = harness.client.put(result, headers=harness.headers, params={**params, "saved": False})
        assert removed.status_code == 200 and not removed.json()["saved"]
        assert listed() == []
        replies = [r for r in harness.history(first.session_id) if r["role"] == "assistant"]
        assert len(replies) == 2 and replies[0]["id"] == reply["id"]
    finally:
        harness.close()
