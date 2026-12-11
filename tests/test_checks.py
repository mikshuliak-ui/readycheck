from pathlib import Path

from readycheck import checks

SAMPLE = str(Path(__file__).resolve().parents[1] / "examples" / "sample-submission")


def test_tree_flags_env_and_missing_license():
    t = checks.project_tree(SAMPLE)
    assert t["has_readme"] and t["has_env_file"]
    assert not t["has_license"] and not t["has_tests"]


def test_secret_scan_reports_location_not_value():
    s = checks.secret_scan(SAMPLE)
    assert s["count"] == 1
    f = s["findings"][0]
    assert f["file"].endswith("app.py") and "sk-" not in str(f)


def test_readme_sections():
    r = checks.readme_report(SAMPLE)
    assert r["found"] and not r["sections"]["how_to_run"] and not r["commands"]


def test_score_sample_is_not_ready():
    s = checks.score(checks.project_tree(SAMPLE), checks.readme_report(SAMPLE), checks.secret_scan(SAMPLE))
    assert s["percent"] < 60


def test_readycheck_itself_passes(tmp_path):
    root = str(Path(__file__).resolve().parents[1])
    s = checks.score(checks.project_tree(root), checks.readme_report(root), {"count": 0})
    assert s["checks"]["README present"]


def test_read_file_blocks_escape():
    import pytest
    with pytest.raises(ValueError):
        checks.read_text_file(SAMPLE, "../../../etc/passwd")


def test_stage_classification():
    from readycheck.tracing import stage_of
    assert stage_of({"messages": [{"role": "system", "content": "You are an internal freshness-routing classifier."}]}) == "freshness_classifier"
    assert stage_of({"messages": [{"role": "system", "content": "Tool-calling contract:\n1."}]}) == "agent_step"
    assert stage_of({"messages": []}) == "other"
