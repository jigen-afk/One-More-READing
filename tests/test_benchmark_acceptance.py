from backend.app.main import create_app
from backend.app.settings import Settings
from evals import run_benchmark


def test_unanswered_clarification_does_not_block_next_benchmark_case(monkeypatch):
    monkeypatch.setattr(run_benchmark.Settings, "from_env", classmethod(
        lambda _cls: Settings(model_api_key="fixture", model_base_url="https://example.test",
                              model_name="fixture"),
    ))
    monkeypatch.setattr(run_benchmark, "create_app", lambda **kwargs: create_app(
        **kwargs, model=lambda _messages: {"action": "clarify", "question": "是指哪部作品？"},
    ))
    dataset = {
        "version": "fixture",
        "semantic_review": "not_graded",
        "corpus": [],
        "cases": [
            {"case_id": name, "split": "development", "family": "no_answer",
             "question": "哪部作品有这段话？", "expected": []}
            for name in ("one", "two")
        ],
    }
    report = run_benchmark.benchmark(dataset, ["agent"], real_model=True)
    assert [(row["case_id"], row["status"]) for row in report["results"]] == [
        ("one", "waiting_user"),
        ("two", "waiting_user"),
    ]
