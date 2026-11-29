import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location("evaluation_report", Path(__file__).parents[1] / "evals" / "report.py")
report = importlib.util.module_from_spec(spec)
spec.loader.exec_module(report)


def test_skipped_checks_cannot_be_reported_as_passed(tmp_path):
    junit = tmp_path / "junit.xml"
    junit.write_text('<testsuites><testsuite><testcase name="ready" time="0.2"/><testcase name="needs_key"><skipped message="not configured"/></testcase></testsuite></testsuites>')
    result = report.summarize(junit)
    assert result["counts"] == {"passed": 1, "failed": 0, "error": 0, "skipped": 1}
    assert result["deterministic_status"] == "incomplete"
    assert result["release_approved"] is False


def test_empty_run_is_not_success(tmp_path):
    junit = tmp_path / "junit.xml"
    junit.write_text("<testsuites/>")
    assert report.summarize(junit)["deterministic_status"] == "incomplete"


def test_failure_blocks_report(tmp_path):
    junit = tmp_path / "junit.xml"
    junit.write_text('<testsuites><testsuite><testcase name="broken"><failure message="duplicate note"/></testcase></testsuite></testsuites>')
    result = report.summarize(junit)
    assert result["deterministic_status"] == "failed"
    assert result["tests"][0]["detail"] == "duplicate note"
