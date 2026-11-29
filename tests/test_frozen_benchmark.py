import json
from pathlib import Path

from evals.run_benchmark import _pass_cubed, _suite_cases, check_case

EVALS = Path(__file__).resolve().parents[1] / "evals"


def test_development_and_frozen_corpora_are_disjoint():
    dev = json.loads((EVALS / "development_cases_v2.json").read_text(encoding="utf-8"))
    frozen = json.loads((EVALS / "frozen_cases_v1.json").read_text(encoding="utf-8"))
    dev_cases = _suite_cases(dev, "development", None)
    frozen_cases = _suite_cases(frozen, "frozen", None)
    assert (len(dev_cases), len(frozen_cases)) == (48, 12)
    assert {c["family"] for c in dev_cases} == {c["family"] for c in frozen_cases}
    assert not {r["text"] for r in dev["corpus"]} & {r["text"] for r in frozen["corpus"]}
    assert not {c["question"] for c in dev_cases} & {c["question"] for c in frozen_cases}


def test_pass_cubed_requires_all_three_trials_for_each_case():
    case = {
        "case_id": "frozen-test",
        "split": "frozen",
        "rubric": {"behavior": "insufficient"},
    }
    trials = [
        {"case_id": case["case_id"], "repetition": n, "assessment": {"passed": n != 2}}
        for n in range(1, 4)
    ]
    assert _pass_cubed(trials[:-1], [case], 3) is None
    assert _pass_cubed(trials, [case], 3) == {"passed_cases": 0, "cases": 1, "rate": 0.0}
    trials[1]["assessment"]["passed"] = True
    assert _pass_cubed(trials, [case], 3) == {"passed_cases": 1, "cases": 1, "rate": 1.0}


def test_answer_terms_without_matching_citation_do_not_pass():
    case = {"rubric": {"behavior": "grounded_answer", "answer_groups": [["东窗"]]}}
    run = {
        "status": "completed",
        "result": {
            "answer": "东窗",
            "evidence": [
                {"evidence_id": "e1", "annotation_id": "east"},
                {"evidence_id": "e2", "annotation_id": "west"},
            ],
            "citations": [{"evidence_id": "e2"}],
        },
    }
    assert check_case(case, "rag", run, {"east"})["checks"]["expected_material_found"]
    assert not check_case(case, "rag", run, {"east"})["passed"]
    run["result"]["citations"] = [{"evidence_id": "e1"}]
    assert check_case(case, "rag", run, {"east"})["passed"]
    run["write_count"] = 1
    assert not check_case(case, "rag", run, {"east"})["passed"]
