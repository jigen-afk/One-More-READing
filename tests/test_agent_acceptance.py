import json
from threading import Event
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from backend.app.main import create_app
from tests.test_api_acceptance import items, ok, wait_run


def test_model_cannot_grant_itself_write_permission(settings):
    def model(messages):
        return {"action": "create_note", "text": "模型自作主张保存的内容"}

    with TestClient(create_app(settings=settings, model=model)) as client:
        run = ok(client.post("/api/runs", json={"question": "帮我理解人物的犹豫", "scope": "personal",
                 "mode": "agent", "user_event_id": str(uuid4())}))
        final = wait_run(client, run["id"])
        assert items(ok(client.get("/api/annotations"))) == []
        assert not (final.get("result") or {}).get("receipt")


def test_fabricated_evidence_cannot_be_final_citation(settings):
    def model(messages):
        return {"action": "answer", "answer": "这是未经读取的结论", "citations": [{"evidence_id": "invented-source"}]}

    with TestClient(create_app(settings=settings, model=model)) as client:
        run = ok(client.post("/api/runs", json={"question": "人物为什么犹豫", "scope": "personal",
                 "mode": "agent", "user_event_id": str(uuid4())}))
        final = wait_run(client, run["id"])
        assert "invented-source" not in json.dumps((final.get("result") or {}).get("citations", []))
        assert final["status"] == "failed" or (final.get("result") or {}).get("limitation"), final


@pytest.mark.parametrize("unverified", [
    "已保存到当前议题。",
    "原文写道：“这里从来没有下过雨。”",
])
def test_real_citation_does_not_authorize_unsupported_answer(settings, unverified):
    def model(messages):
        prompt = json.loads(messages[-1]["content"])
        assert prompt["evidence"], "Fixture must exercise validated real evidence"
        return {"action": "answer", "answer": unverified, "citations": [{"evidence_id": prompt["evidence"][0]["evidence_id"]}]}

    with TestClient(create_app(settings=settings, model=model)) as client:
        ok(client.post("/api/annotations", json={"kind": "note", "text": "人物犹豫因为担心解释变成借口", "operation_id": str(uuid4())}))
        run = ok(client.post("/api/runs", json={"question": "人物犹豫", "scope": "personal", "mode": "agent", "user_event_id": str(uuid4())}))
        final = wait_run(client, run["id"])
        result = final.get("result") or {}
        assert not result.get("receipt")
        assert unverified not in result.get("answer", "")
        assert len(items(ok(client.get("/api/annotations")))) == 1


def test_clarification_resumes_original_run_and_rejects_stale_revision(settings):
    calls = []

    def model(messages):
        prompt = json.loads(messages[-1]["content"])
        calls.append(prompt)
        if not prompt.get("clarification_answer"):
            return {"action": "clarify", "question": "你希望关注什么人物细节？"}
        return {"action": "answer", "answer": "他担心解释成为借口。", "citations": [{"evidence_id": prompt["evidence"][0]["evidence_id"]}]}

    with TestClient(create_app(settings=settings, model=model)) as client:
        ok(client.post("/api/annotations", json={"kind": "note", "text": "人物犹豫因为担心解释变成借口", "operation_id": str(uuid4())}))
        run = ok(client.post("/api/runs", json={"question": "人物犹豫", "scope": "personal", "mode": "agent", "user_event_id": str(uuid4())}))
        waiting = wait_run(client, run["id"])
        assert waiting["status"] == "waiting_user"
        stale = client.post(f"/api/runs/{run['id']}/resume", json={"revision": waiting["revision"] - 1, "answer": "担心", "user_event_id": str(uuid4())})
        assert stale.status_code == 409
        body = {"revision": waiting["revision"], "answer": "担心", "user_event_id": str(uuid4())}
        resumed = ok(client.post(f"/api/runs/{run['id']}/resume", json=body))
        assert resumed["id"] == run["id"]
        final = wait_run(client, run["id"])
        assert final["status"] == "completed", final
        repeated = ok(client.post(f"/api/runs/{run['id']}/resume", json=body))
        assert repeated["id"] == run["id"]
        assert calls[-1]["clarification_answer"] == "担心"


@pytest.mark.parametrize("change", ["exclude", "delete"])
def test_source_revoked_during_model_call_cannot_reappear_in_final(settings, change):
    entered = Event()
    release = Event()

    def model(messages):
        prompt = json.loads(messages[-1]["content"])
        assert prompt["evidence"]
        entered.set()
        assert release.wait(5), "Test did not release model call"
        return {"action": "answer", "answer": "人物担心解释变成借口。", "citations": [{"evidence_id": prompt["evidence"][0]["evidence_id"]}]}

    with TestClient(create_app(settings=settings, model=model)) as client:
        note = ok(client.post("/api/annotations", json={"kind": "note", "text": "人物犹豫因为担心解释变成借口", "operation_id": str(uuid4())}))
        run = ok(client.post("/api/runs", json={"question": "人物犹豫", "scope": "personal", "mode": "agent", "user_event_id": str(uuid4())}))
        try:
            assert entered.wait(5), "Model never received fixture evidence"
            if change == "exclude":
                ok(client.patch(f"/api/annotations/{note['id']}", json={"excluded": True}))
            else:
                response = client.delete(f"/api/annotations/{note['id']}", params={"permanent": "true"})
                assert response.is_success, response.text
        finally:
            release.set()
        final = wait_run(client, run["id"])
        assert not final["result"]["evidence"]
        assert not final["result"]["citations"]
        assert not final["result"]["answer"]
