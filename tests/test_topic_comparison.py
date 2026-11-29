import json

from fastapi.testclient import TestClient

from backend.app.main import create_app
from tests.test_api_acceptance import ok, wait_run


def test_comparison_followup_keeps_topic_book_when_new_book_is_missing(client):
    store = client.app.state.store
    book = store.ensure_source_book("local", "fixture", "a", "窗前的故事")
    store.import_annotations("local", "fixture", [
        {"source_id": "a1", "kind": "highlight", "book_id": book["id"], "text": "她隔着窗看见了多年不见的朋友。"},
    ])
    topic = ok(client.post("/api/topics", json={"title": "我对《窗前的故事》中哪些地方印象深刻"}))
    run = ok(client.post("/api/runs", json={
        "topic_id": topic["id"], "question": "**和《另一部小说》有哪些微妙联系**",
        "mode": "search", "user_event_id": "compare-one",
    }))
    result = wait_run(client, run["id"])["result"]
    assert {e["book_id"] for e in result["evidence"]} == {book["id"]}
    assert "已找到《窗前的故事》的材料" in result["limitation"]
    assert "暂未找到《另一部小说》" in result["limitation"]


def test_comparison_requires_citations_from_both_books(settings):
    def model(messages):
        prompt = json.loads(messages[-1]["content"])
        assert set(prompt["comparison_books"]) == {"《窗前的故事》", "《桥上的故事》"}
        assert len({item["book_id"] for item in prompt["evidence"]}) == 2
        return {"answer": "它们都有别离的场景。", "sources": [1]}

    with TestClient(create_app(settings=settings, model=model)) as client:
        store = client.app.state.store
        for name in ("窗前的故事", "桥上的故事"):
            book = store.ensure_source_book("local", "fixture", name, name)
            store.import_annotations("local", "fixture", [
                {"source_id": name, "kind": "highlight", "book_id": book["id"], "text": f"{name}中的告别。"},
            ])
        topic = ok(client.post("/api/topics", json={"title": "回顾《窗前的故事》"}))
        run = ok(client.post("/api/runs", json={
            "topic_id": topic["id"], "question": "和《桥上的故事》有哪些联系？",
            "mode": "rag", "user_event_id": "compare-two",
        }))
        result = wait_run(client, run["id"])["result"]
        assert len(result["evidence"]) == 2
        assert not result["answer"]
