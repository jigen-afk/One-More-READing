"""Black-box checks of the actual product API; no production database access."""
from __future__ import annotations

import time
from uuid import uuid4

from fastapi.testclient import TestClient

from backend.app.main import create_app


def ok(response):
    assert response.status_code in (200, 201, 202), response.text
    return response.json()


def items(payload):
    if isinstance(payload, list):
        return payload
    for key in ("items", "records", "annotations", "passages", "books", "topics"):
        if isinstance(payload.get(key), list):
            return payload[key]
    raise AssertionError(f"Expected list response, got {payload!r}")


def import_text(client, text):
    return ok(client.post("/api/books/import", params={"filename": "reading.txt", "title": "犹豫的故事"},
                          content=text.encode("utf-8"), headers={"Content-Type": "application/octet-stream"}))


def wait_run(client, run_id):
    for _ in range(100):
        run = ok(client.get(f"/api/runs/{run_id}"))
        if run["status"] in ("completed", "failed", "cancelled", "waiting_user"):
            return run
        time.sleep(0.02)
    raise AssertionError(f"Run {run_id} did not stop within test deadline")


def create_note(client, text="我更关心人物为什么犹豫", operation_id=None):
    return ok(client.post("/api/annotations", json={"kind": "note", "text": text,
              "operation_id": operation_id or str(uuid4())}))


def test_txt_import_and_exact_context(client, source_text):
    imported = import_text(client, source_text)
    book_id = imported.get("book_id") or imported["id"]
    passages = items(ok(client.get(f"/api/books/{book_id}/passages")))
    assert passages
    assert any("🙂他把信放回口袋" in p["text"] for p in passages)


def test_epub_import_real_parser(client, epub_bytes):
    imported = ok(client.post("/api/books/import", params={"filename": "fixture.epub"}, content=epub_bytes))
    book_id = imported.get("book_id") or imported["id"]
    passages = items(ok(client.get(f"/api/books/{book_id}/passages")))
    assert any("昨天的沉默" in p["text"] for p in passages)


def test_duplicate_file_import(client, source_text):
    first = import_text(client, source_text)
    second = import_text(client, source_text)
    assert (first.get("book_id") or first["id"]) == (second.get("book_id") or second["id"])
    assert len(items(ok(client.get("/api/books")))) == 1


def test_unicode_highlight_uses_codepoints(client, source_text):
    imported = import_text(client, source_text)
    book_id = imported.get("book_id") or imported["id"]
    passage = next(p for p in items(ok(client.get(f"/api/books/{book_id}/passages"))) if "🙂" in p["text"])
    start = passage["text"].index("🙂")
    end = start + len("🙂他把信")
    saved = ok(client.post("/api/annotations", json={"kind": "highlight", "passage_id": passage["id"],
              "start": start, "end": end, "operation_id": str(uuid4())}))
    assert saved["text"] == "🙂他把信"


def test_note_idempotency_and_restart(client, settings):
    operation_id = str(uuid4())
    first = create_note(client, operation_id=operation_id)
    assert create_note(client, operation_id=operation_id)["id"] == first["id"]
    with TestClient(create_app(settings=settings)) as restarted:
        assert create_note(restarted, operation_id=operation_id)["id"] == first["id"]
        notes = items(ok(restarted.get("/api/annotations")))
        assert len([n for n in notes if n["id"] == first["id"]]) == 1


def test_recycle_restore_and_permanent_delete(client):
    note = create_note(client)
    deleted = client.delete(f"/api/annotations/{note['id']}")
    assert deleted.is_success, deleted.text
    assert note["id"] not in {n["id"] for n in items(ok(client.get("/api/annotations")))}
    assert note["id"] in {n["id"] for n in items(ok(client.get("/api/annotations", params={"trash": "true"})))}
    assert client.post(f"/api/annotations/{note['id']}/restore").is_success
    assert note["id"] in {n["id"] for n in items(ok(client.get("/api/annotations")))}
    assert client.delete(f"/api/annotations/{note['id']}", params={"permanent": "true"}).is_success
    assert not client.post(f"/api/annotations/{note['id']}/restore").is_success


def test_excluded_note_remains_manageable(client):
    note = create_note(client)
    ok(client.patch(f"/api/annotations/{note['id']}", json={"excluded": True}))
    notes = items(ok(client.get("/api/annotations")))
    assert next(n for n in notes if n["id"] == note["id"])["excluded"] is True
    run = ok(client.post("/api/runs", json={"question": "人物为什么犹豫", "scope": "personal",
             "mode": "search", "user_event_id": str(uuid4())}))
    final = wait_run(client, run["id"])
    assert note["text"] not in str(final.get("result"))


def test_missing_credentials_are_not_successful_sync(client):
    response = client.post("/api/integrations/weread/sync")
    assert response.status_code in (400, 409, 422, 503), response.text
    assert "config" in response.text.lower() or "配置" in response.text or "key" in response.text.lower()


def test_missing_model_has_explicit_limitation(client):
    run = ok(client.post("/api/runs", json={"question": "人物为什么犹豫", "scope": "personal",
             "mode": "agent", "user_event_id": str(uuid4())}))
    final = wait_run(client, run["id"])
    result = final.get("result") or {}
    assert final["status"] == "failed" or result.get("limitation"), final


def test_sse_has_terminal_run_snapshot(client):
    run = ok(client.post("/api/runs", json={"question": "寻找阅读材料", "scope": "personal",
             "mode": "search", "user_event_id": str(uuid4())}))
    final = wait_run(client, run["id"])
    response = client.get(f"/api/runs/{run['id']}/events")
    assert response.status_code == 200
    assert "text/event-stream" in response.headers["content-type"]
    assert "event: run" in response.text
    assert final["status"] in response.text


def test_export_contains_user_note(client):
    note = create_note(client)
    exported = ok(client.get("/api/export"))
    assert note["text"] in str(exported)


def test_imported_notes_deduplicate_and_preserve_local_revision(client):
    payload = {"provider": "fixture", "records": [{"source_id": "remote-note-1", "kind": "note", "text": "第一次阅读时的想法"}]}
    ok(client.post("/api/annotations/import", json=payload))
    notes = items(ok(client.get("/api/annotations")))
    assert len(notes) == 1
    note = notes[0]
    local_text = "重读后补充：我更关心人物为什么犹豫"
    ok(client.patch(f"/api/annotations/{note['id']}", json={"text": local_text, "expected_version": note["version"]}))
    ok(client.post("/api/annotations/import", json=payload))
    notes = items(ok(client.get("/api/annotations")))
    assert len(notes) == 1
    assert notes[0]["text"] == local_text


def test_permanently_deleted_import_does_not_resurrect(client):
    payload = {"provider": "fixture", "records": [{"source_id": "remote-note-delete", "kind": "note", "text": "即将删除的个人想法"}]}
    ok(client.post("/api/annotations/import", json=payload))
    note = items(ok(client.get("/api/annotations")))[0]
    assert client.delete(f"/api/annotations/{note['id']}", params={"permanent": "true"}).is_success
    ok(client.post("/api/annotations/import", json=payload))
    assert items(ok(client.get("/api/annotations"))) == []


def test_edit_with_stale_version_is_rejected(client):
    note = create_note(client)
    ok(client.patch(f"/api/annotations/{note['id']}", json={"text": "第一次修改", "expected_version": note["version"]}))
    response = client.patch(f"/api/annotations/{note['id']}", json={"text": "过期修改", "expected_version": note["version"]})
    assert response.status_code == 409, response.text
    assert items(ok(client.get("/api/annotations")))[0]["text"] == "第一次修改"


def test_unknown_passage_cannot_create_highlight(client):
    response = client.post("/api/annotations", json={"kind": "highlight", "passage_id": "missing-passage",
                           "start": 0, "end": 2, "operation_id": str(uuid4())})
    assert response.status_code in (400, 404, 422), response.text
    assert items(ok(client.get("/api/annotations"))) == []


def test_save_after_commit_timeout_replays_same_receipt(client, monkeypatch):
    topic = ok(client.post("/api/topics", json={"title": "人物为什么犹豫"}))
    original = client.app.state.store.save_note
    committed = []

    def lose_first_receipt(*args, **kwargs):
        result = original(*args, **kwargs)
        committed.append(result)
        if len(committed) == 1:
            raise TimeoutError("Injected after successful database commit, before response")
        return result

    monkeypatch.setattr(client.app.state.store, "save_note", lose_first_receipt)
    run = ok(client.post("/api/runs", json={"topic_id": topic["id"], "question": "把“我更关心人物为什么犹豫”保存到当前议题",
             "scope": "personal", "user_event_id": str(uuid4())}))
    final = wait_run(client, run["id"])
    assert final["status"] == "completed", final
    assert len(committed) >= 2, "Expected retry after post-commit timeout"
    notes = items(ok(client.get("/api/annotations")))
    assert len(notes) == 1
    assert notes[0]["text"] == "我更关心人物为什么犹豫"
    assert notes[0]["topic_id"] == topic["id"]
    assert final["result"].get("receipt"), final


def test_unrelated_question_does_not_retrieve_only_common_words(client):
    create_note(client, text="林舟把信放回口袋。他担心自己的解释变成借口。")
    run = ok(client.post("/api/runs", json={"question": "量子纠缠实验的具体温度", "scope": "personal",
             "mode": "search", "user_event_id": str(uuid4())}))
    final = wait_run(client, run["id"])
    assert final["status"] == "completed", final
    assert final["result"]["evidence"] == []
    assert final["outcome"] == "insufficient_evidence"
