import json

import pytest
from sqlalchemy import update

from backend.app.agent import Review, SkillRegistry
from backend.app.run_store import RunStore, runs
from backend.app.store import DataStore


class WorkerLost(Exception):
    pass


@pytest.mark.parametrize("withdraw_source", [False, True])
def test_review_recovers_completed_tool_and_rereads_current_sources(tmp_path, withdraw_source):
    url = f"sqlite:///{(tmp_path / 'reading.db').as_posix()}"
    store = DataStore(url)
    store.initialize()
    runtime = RunStore(store.engine, store._write)
    runtime.initialize()
    store.save_note("local", "山门守卫要求验明身份。", None, "note-1")
    extra = store.save_note("local", "蓝色铜牌是旧城留下的通行证。", None, "note-2")
    runtime.create("local", {"topic_id": None, "user_event_id": "case-1", "question": "山门守卫",
                             "scope": "personal", "mode": "agent"}, {"skills": {}, "external_search": False})
    lost_lease = runtime.claim()
    skills = SkillRegistry()

    def interrupted(messages):
        data = json.loads(messages[-1]["content"])
        if len(data["evidence"]) == 1:
            return {"action": "search", "query": "蓝色铜牌"}
        raise WorkerLost

    try:
        with pytest.raises(WorkerLost):
            Review(lost_lease, store, runtime, interrupted, None, skills, []).run()
        saved = runtime.load_checkpoint(lost_lease)
        assert len(saved["refs"]) == 2
        assert "蓝色铜牌" not in json.dumps(saved, ensure_ascii=False)
    finally:
        store.close()

    restarted = DataStore(url)
    recover = RunStore(restarted.engine, restarted._write)
    try:
        with restarted.engine.begin() as conn:
            conn.execute(update(runs).where(runs.c.id == lost_lease["id"]).values(lease_until=0))
        if withdraw_source:
            restarted.change_annotation("local", extra["id"], excluded=True)
        reclaimed = recover.claim()
        assert not recover.save_checkpoint(lost_lease, {})

        def answer(messages):
            data = json.loads(messages[-1]["content"])
            assert len(data["evidence"]) == (1 if withdraw_source else 2)
            return {"answer": "守卫需要验明身份。", "sources": [1]}

        review = Review(reclaimed, restarted, recover, answer, None, skills, [])
        result, clarification = review.run()
        assert clarification is None and result["answer"]
        assert sum(event.get("name") == "search_annotations" for event in review.trace) == 2
        recover.finish(reclaimed, status="completed", result=result)
        assert recover.load_checkpoint(reclaimed) is None
    finally:
        restarted.close()
