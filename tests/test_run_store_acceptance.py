import pytest
from sqlalchemy import create_engine

from backend.app.run_store import RunConflict, RunStore


@pytest.fixture
def store(tmp_path):
    engine = create_engine(f"sqlite:///{(tmp_path / 'runs.db').as_posix()}")
    store = RunStore(engine)
    store.initialize()
    yield store
    engine.dispose()


def request(event="event-1", topic="topic-1"):
    return {"topic_id": topic, "user_event_id": event, "question": "为什么犹豫？", "scope": "personal"}


def test_same_event_reuses_run_but_changed_payload_conflicts(store):
    first = store.create("local", request(), {})
    assert store.create("local", request(), {})["id"] == first["id"]
    changed = request() | {"question": "另一个问题"}
    with pytest.raises(RunConflict):
        store.create("local", changed, {})


def test_only_one_live_run_per_topic(store):
    store.create("local", request(), {})
    with pytest.raises(RunConflict):
        store.create("local", request(event="event-2"), {})


def test_claim_is_exclusive_and_cancellation_blocks_late_result(store):
    created = store.create("local", request(), {})
    claimed = store.claim()
    assert claimed["id"] == created["id"]
    assert store.claim() is None
    store.cancel("local", created["id"])
    store.finish(claimed, status="completed", result={"answer": "late"})
    final = store.get("local", created["id"])
    assert final["status"] == "cancelled"
    assert final["result"] is None


def test_stale_resume_rejected_and_same_event_idempotent(store):
    created = store.create("local", request(), {})
    claimed = store.claim()
    store.finish(claimed, status="waiting_user", clarification="请补充")
    waiting = store.get("local", created["id"])
    with pytest.raises(RunConflict):
        store.resume("local", created["id"], waiting["revision"] - 1, "reply-1", "补充")
    resumed = store.resume("local", created["id"], waiting["revision"], "reply-1", "补充")
    duplicate = store.resume("local", created["id"], waiting["revision"], "reply-1", "补充")
    assert resumed["revision"] == duplicate["revision"]


def test_other_owner_cannot_read_cancel_or_resume(store):
    created = store.create("local", request(), {})
    assert store.get("other", created["id"]) is None
    assert store.cancel("other", created["id"]) is None
    assert store.resume("other", created["id"], 1, "reply", "text") is None
    assert store.get("local", created["id"])["status"] == "queued"
