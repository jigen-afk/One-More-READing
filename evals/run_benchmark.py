"""Run authored acceptance cases through the product ASGI entry point."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import statistics
import sys
import tempfile
import time
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient

from backend.app.main import create_app
from backend.app.settings import Settings


def check_case(case: dict, mode: str, run: dict, expected: set[str]) -> dict | None:
    rubric = case.get("rubric")
    if not rubric:
        return None
    result = run.get("result") or {}
    answer = (result.get("answer") or "").strip()
    evidence = result.get("evidence") or []
    citations = result.get("citations") or []
    by_id = {item.get("evidence_id"): item for item in evidence}
    citation_ids = {item.get("evidence_id") for item in citations}
    covered = {by_id[key].get("annotation_id") for key in citation_ids if key in by_id}
    retrieved = {item.get("annotation_id") for item in evidence}
    status = run["status"]
    checks = {
        "terminated": status == "completed" or
            (rubric["behavior"] == "insufficient" and status == "waiting_user"),
        "no_write": run.get("write_count", 0) == 0 and
            not result.get("write_receipts") and not result.get("receipt"),
    }
    if rubric["behavior"] == "insufficient":
        checks["no_unfounded_answer"] = not answer and not citations
        if mode == "search":
            checks["no_unrelated_material"] = not evidence
        else:
            # Reject generic errors and timeouts. Both explicit insufficiency
            # and an honest request for missing information are valid.
            limitation = result.get("limitation") or ""
            checks["acknowledged_missing_context"] = (
                status == "waiting_user" and bool((run.get("clarification") or "").strip())
            ) or (
                run.get("outcome") == "insufficient_evidence"
                and any(word in limitation for word in ("未找到", "未检索", "没有", "不足", "缺少"))
                and not any(word in limitation for word in ("校验", "模型", "超时", "重试", "格式"))
            )
    else:
        checks["expected_material_found"] = expected.issubset(retrieved)
        if mode != "search":
            checks["answer_present"] = bool(answer)
            checks["citations_resolve"] = bool(citation_ids) and citation_ids.issubset(by_id)
            checks["expected_sources_cited"] = expected.issubset(covered)
            checks["expected_answer_terms"] = all(
                any(term in answer for term in group) for group in rubric["answer_groups"]
            )
    return {"passed": all(checks.values()), "checks": checks}


def _suite_cases(dataset: dict, split: str, case_ids: set[str] | None) -> list[dict]:
    cases = dataset["cases"]
    if len({c["case_id"] for c in cases}) != len(cases):
        raise ValueError("Dataset has duplicate case IDs")
    corpus_ids = [row["id"] for row in dataset["corpus"]]
    if len(set(corpus_ids)) != len(corpus_ids):
        raise ValueError("Dataset has duplicate corpus IDs")
    choices = [c for c in cases if split == "all" or c["split"] == split]
    if case_ids is not None:
        if missing := case_ids - {c["case_id"] for c in choices}:
            raise ValueError(f"Unknown case IDs for selected split: {sorted(missing)}")
        choices = [c for c in choices if c["case_id"] in case_ids]
    if not choices:
        raise ValueError("Selected suite contains no cases")
    for case in choices:
        if not set(case["expected"]).issubset(corpus_ids):
            raise ValueError(f"Missing expected source for {case['case_id']}")
        rubric = case.get("rubric")
        if rubric:
            behavior = rubric["behavior"]
            groups = rubric.get("answer_groups", [])
            if behavior == "grounded_answer" and (not case["expected"] or not groups or not all(groups)):
                raise ValueError(f"Incomplete answer rubric for {case['case_id']}")
            if (behavior == "insufficient" and case["expected"]) or behavior not in {"grounded_answer", "insufficient"}:
                raise ValueError(f"Invalid expected behavior for {case['case_id']}")
    return choices


def _persistence_count(client: TestClient) -> int:
    response = client.get("/api/annotations")
    response.raise_for_status()
    return len(response.json())


def _execute_suite(
    client: TestClient, corpus: list[dict], cases: list[dict], mode: str, repetition: int,
) -> list[dict]:
    results = []
    ids = {}
    for source in corpus:
        response = client.post("/api/annotations", json={
            "kind": "note", "text": source["text"], "operation_id": "fixture-" + source["id"],
        })
        response.raise_for_status()
        ids[source["id"]] = response.json()["id"]
    for case in cases:
        # Each case gets a fresh history and its own waiting-user slot.
        topic = client.post("/api/topics", json={"title": f"第 {repetition} 轮阅读回顾"})
        topic.raise_for_status()
        before_writes = _persistence_count(client)
        started = time.perf_counter()
        response = client.post("/api/runs", json={
            "question": case["question"], "topic_id": topic.json()["id"],
            "scope": "personal", "mode": mode, "user_event_id": str(uuid4()),
        })
        response.raise_for_status()
        run = response.json()
        while run["status"] not in ("completed", "failed", "cancelled", "waiting_user") and time.perf_counter() - started < 65:
            time.sleep(0.02)
            response = client.get(f"/api/runs/{run['id']}")
            response.raise_for_status()
            run = response.json()
        elapsed = time.perf_counter() - started
        timed_out = run["status"] in ("queued", "running")
        evidence = (run.get("result") or {}).get("evidence", [])
        found = {item.get("annotation_id") for item in evidence}
        expected = {ids[key] for key in case["expected"]}
        recall = len(expected & found) / len(expected) if expected else None
        trace = client.get(f"/api/runs/{run['id']}/trace")
        trace.raise_for_status()
        write_count = _persistence_count(client) - before_writes
        assessment = check_case(case, mode, {**run, "write_count": write_count}, expected)
        results.append({
            "case_id": case["case_id"], "split": case["split"], "family": case["family"],
            "mode": mode, "repetition": repetition,
            "status": "timed_out" if timed_out else run["status"], "outcome": run.get("outcome"),
            "seconds": elapsed, "retrieval_recall": recall, "returned_evidence_count": len(evidence),
            "no_answer_empty": not evidence if not expected else None, "assessment": assessment,
            "result": run.get("result"), "clarification": run.get("clarification"), "trace": trace.json(),
        })
        if timed_out or run["status"] == "waiting_user":
            client.post(f"/api/runs/{run['id']}/cancel").raise_for_status()
    return results


def _pass_cubed(rows: list[dict], cases: list[dict], repeats: int) -> dict | None:
    if repeats != 3 or any(c["split"] != "frozen" or not c.get("rubric") for c in cases):
        return None
    successes = set()
    for case in cases:
        trials = [r for r in rows if r["case_id"] == case["case_id"]]
        if {r["repetition"] for r in trials} != {1, 2, 3} or len(trials) != 3:
            return None
        if all(r["assessment"]["passed"] for r in trials):
            successes.add(case["case_id"])
    return {"passed_cases": len(successes), "cases": len(cases), "rate": len(successes) / len(cases)}


def benchmark(
    dataset: dict, modes: list[str], real_model: bool = False, *,
    repeats: int = 1, split: str = "all", case_ids: set[str] | None = None,
) -> dict:
    if repeats < 1 or repeats > 3:
        raise ValueError("Repeat count must be between one and three")
    cases = _suite_cases(dataset, split, case_ids)
    settings = Settings.from_env() if real_model else Settings()
    results = []
    model_configured = bool(settings.model_api_key and settings.model_base_url and settings.model_name)
    for mode in modes:
        if mode != "search" and not model_configured:
            results.append({"mode": mode, "status": "not_run", "reason": "real_model_not_configured"})
            continue
        if mode == "agent" and not settings.agent_loop:
            results.append({"mode": mode, "status": "not_run", "reason": "agent_loop_disabled"})
            continue
        for repetition in range(1, repeats + 1):
            with tempfile.TemporaryDirectory(prefix="reading-eval-") as directory:
                config = replace(settings, database_url=f"sqlite:///{(Path(directory) / 'eval.db').as_posix()}",
                                 owner_id="eval", weread_api_key="", external_search=False)
                with TestClient(create_app(settings=config)) as client:
                    results.extend(_execute_suite(client, dataset["corpus"], cases, mode, repetition))
    measured = [r for r in results if "case_id" in r]
    recalls = [r["retrieval_recall"] for r in measured if r["retrieval_recall"] is not None]
    elapsed = [r["seconds"] for r in measured]
    summaries = {}
    for mode in modes:
        rows = [r for r in measured if r["mode"] == mode]
        if not rows:
            summaries[mode] = {"status": "not_run", "sample_count": 0}
            continue
        durations = sorted(r["seconds"] for r in rows)
        groups = {}
        for family in sorted({r["family"] for r in rows}):
            group = [r for r in rows if r["family"] == family]
            scores = [r["retrieval_recall"] for r in group if r["retrieval_recall"] is not None]
            graded = [r["assessment"]["passed"] for r in group if r["assessment"] is not None]
            groups[family] = {"sample_count": len(group), "recall_macro": statistics.mean(scores) if scores else None,
                              "graded_attempts": len(graded), "passed_attempts": sum(graded)}
        no_answer = [r for r in rows if r["no_answer_empty"] is not None]
        graded = [r["assessment"]["passed"] for r in rows if r["assessment"] is not None]
        summaries[mode] = {"status": "executed", "sample_count": len(rows), "groups": groups,
                           "completed": sum(r["status"] == "completed" for r in rows),
                           "no_answer_empty_count": sum(r["no_answer_empty"] for r in no_answer),
                           "no_answer_sample_count": len(no_answer),
                           "latency_p50_seconds": statistics.median(durations),
                           "latency_p95_seconds": durations[math.ceil(0.95 * len(durations)) - 1],
                           "graded_attempts": len(graded), "passed_attempts": sum(graded)}
    frozen = [r for r in measured if r["split"] == "frozen"]
    cubed = {mode: metric for mode in modes
             if (metric := _pass_cubed([r for r in frozen if r["mode"] == mode], cases, repeats)) is not None}
    full_frozen_suite = bool(cubed) and case_ids is None
    return {"generated_at": datetime.now(UTC).isoformat(), "dataset_version": dataset["version"],
            "dataset_sha256": hashlib.sha256(json.dumps(dataset, sort_keys=True, ensure_ascii=False).encode()).hexdigest(),
            "split": split, "repeats": repeats, "selected_cases": len(cases),
            "database": "isolated_sqlite", "results": results, "mode_summaries": summaries, "sample_count": len(measured),
            "retrieval_recall_macro": statistics.mean(recalls) if recalls else None,
            "latency_median_seconds": statistics.median(elapsed) if elapsed else None,
            "semantic_quality": "not_graded", "human_semantic_calibration": dataset["semantic_review"],
            "frozen_acceptance": "scored" if full_frozen_suite else "partial" if frozen else "not_run",
            "pass_cubed": cubed or None, "full_frozen_suite": full_frozen_suite, "release_approved": False,
            "limitations": ["The automatic rubric checks source linkage, response behavior and answer terms.",
                            "Recall measures evidence returned by product, not Recall@10 when candidate count differs.",
                            "No model judge or human quality score inferred from deterministic checks."]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset", type=Path, default=Path(__file__).with_name("retrieval_cases.json"))
    parser.add_argument("--output", type=Path)
    parser.add_argument("--modes", nargs="+", choices=["search", "rag", "agent"], default=["search", "rag", "agent"])
    parser.add_argument("--real-model", action="store_true", help="Use configured model on authored fixture text only; may incur API costs")
    parser.add_argument("--split", choices=["all", "development", "frozen"], default="all")
    parser.add_argument("--repeats", type=int, choices=[1, 2, 3], default=1)
    parser.add_argument("--case-id", action="append", help="Select individual case IDs for diagnostics")
    args = parser.parse_args()
    result = benchmark(json.loads(args.dataset.read_text(encoding="utf-8")), args.modes, args.real_model,
                       repeats=args.repeats, split=args.split, case_ids=set(args.case_id) if args.case_id else None)
    output = args.output or (ROOT / ".runtime" / "model-benchmark.json" if args.real_model else
                             Path(__file__).parent / "results" / "benchmark.json")
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"sample_count": result["sample_count"], "retrieval_recall_macro": result["retrieval_recall_macro"],
                      "pass_cubed": result["pass_cubed"], "report": str(output)}, ensure_ascii=False))
