from tests.test_api_acceptance import ok, wait_run


def test_annotation_order_uses_origin_time_and_keeps_available_original(client):
    ok(client.post("/api/annotations/import", json={"provider": "weread", "records": [
        {"source_id": "new", "kind": "note", "text": "较新的想法",
         "source_metadata": {"createTime": 1700200000, "abstract": "对应的原文。"}},
        {"source_id": "old", "kind": "note", "text": "较早的想法",
         "source_metadata": {"createTime": 1700100000}},
    ]}))
    default = ok(client.get("/api/annotations"))
    assert [item["text"] for item in default] == ["较新的想法", "较早的想法"]
    assert default[0]["original_text"] == "对应的原文。"
    assert default[1]["original_text"] is None
    forward = ok(client.get("/api/annotations", params={"order": "asc"}))
    assert [item["id"] for item in forward] == [item["id"] for item in reversed(default)]


def test_deleting_topic_purges_history_and_private_records_but_preserves_shared_records(client):
    topic = ok(client.post("/api/topics", json={"title": "将删除"}))
    another = ok(client.post("/api/topics", json={"title": "保留"}))
    topic_id = topic["id"]
    private = ok(client.post("/api/annotations", json={
        "kind": "note", "text": "只属于此议题", "topic_id": topic_id, "operation_id": "private",
    }))
    shared = ok(client.post("/api/annotations", json={
        "kind": "note", "text": "跨议题关联", "topic_id": topic_id, "operation_id": "shared",
    }))
    ok(client.post(f"/api/topics/{another['id']}/annotations/{shared['id']}"))
    payload = {"topic_id": topic_id, "question": "回顾资料", "mode": "search", "user_event_id": "topic-history"}
    run = ok(client.post("/api/runs", json=payload))
    wait_run(client, run["id"])
    assert client.delete(f"/api/topics/{topic_id}").status_code == 204
    assert client.get(f"/api/topics/{topic_id}").status_code == 404
    assert client.get(f"/api/runs/{run['id']}").status_code == 404
    assert client.post("/api/runs", json=payload).status_code == 404
    records = {row["id"]: row for row in ok(client.get("/api/annotations"))}
    assert private["id"] not in records
    assert records[shared["id"]]["topic_id"] is None
    assert [row["id"] for row in ok(client.get(f"/api/topics/{another['id']}"))["annotations"]] == [shared["id"]]
