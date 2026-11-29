"""Summarize actual pytest JUnit evidence without inventing quality scores."""
from __future__ import annotations

import argparse
import json
import xml.etree.ElementTree as ET
from datetime import UTC, datetime
from pathlib import Path


def summarize(junit_path: Path) -> dict:
    root = ET.parse(junit_path).getroot()
    cases = []
    for case in root.iter("testcase"):
        status = "passed"
        detail = None
        for tag in ("error", "failure", "skipped"):
            node = case.find(tag)
            if node is not None:
                status = {"error": "error", "failure": "failed", "skipped": "skipped"}[tag]
                detail = node.get("message") or node.text
                break
        cases.append({"name": case.get("name"), "class": case.get("classname"),
                      "status": status, "seconds": float(case.get("time", "0")), "detail": detail})
    counts = {status: sum(case["status"] == status for case in cases)
              for status in ("passed", "failed", "error", "skipped")}
    return {
        "generated_at": datetime.now(UTC).isoformat(),
        "source": str(junit_path), "counts": counts, "tests": cases,
        "deterministic_status": "failed" if counts["failed"] or counts["error"] else
            "incomplete" if counts["skipped"] or not cases else "passed",
        "real_model_evaluation": "not_run",
        "postgresql_integration": "not_run",
        "weread_live_smoke": "not_run",
        "human_semantic_calibration": "pending",
        "reader_value_L3": "not_evaluated",
        "release_approved": False,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--junit", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--weread-smoke", type=Path)
    args = parser.parse_args()
    report = summarize(args.junit)
    if args.weread_smoke:
        live = json.loads(args.weread_smoke.read_text(encoding="utf-8"))
        report["weread_live_smoke"] = live["status"]
        report["weread_live_details"] = live
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"status": report["deterministic_status"], "counts": report["counts"],
                      "report": str(args.output)}, ensure_ascii=False))
