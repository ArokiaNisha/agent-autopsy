import json
from pathlib import Path

from autopsy.models import FAILURE_TYPES
from evals.score import (README_END, README_START, score_run, summarize, render_markdown,
                         tool_call_status, update_readme)

ROOT = Path(__file__).resolve().parent.parent
CASES = json.loads((ROOT / "evals" / "cases.json").read_text(encoding="utf-8"))["cases"]


def test_cases_json_has_12_well_formed_cases():
    assert [c["id"] for c in CASES] == list(range(1, 13))
    for c in CASES:
        assert c["expectedType"] in FAILURE_TYPES and c["expectedType"] in c["acceptableTypes"]
        assert all(t in FAILURE_TYPES for t in c["acceptableTypes"])
        assert c["rootCauseKeywords"], c["id"]
        assert c["input"]["objective"].strip()
        assert any(c["input"][k].strip() for k in ("modelResponse", "toolCall", "toolOutput", "errorMessage")), \
            f"case {c['id']} would be rejected by the API for having no evidence"
        assert all(v.strip() != "(empty)" for v in c["input"].values())


def test_two_cases_per_failure_type():
    counts = {}
    for c in CASES:
        counts[c["expectedType"]] = counts.get(c["expectedType"], 0) + 1
    assert counts == {t: 2 for t in FAILURE_TYPES}


def test_case_input_keys_match_what_the_api_accepts():
    from autopsy.models import DebugRequest
    for c in CASES:
        DebugRequest.model_validate(c["input"])  # raises if a key or rule is wrong


def test_tool_call_status():
    assert [tool_call_status(v) for v in (None, "null", {"a": 1}, [1], '{"a":1}', "{'a':1}", 42)] == \
        ["none", "none", "valid", "valid", "valid", "invalid", "invalid"]


def _ok(t, rc, tc=None):
    return {"ok": True, "diagnosis": {"failure_type": t, "root_cause": rc, "corrected_tool_call": tc}}


def test_score_run_also_acceptable_type_and_case_insensitive_keyword():
    c8 = CASES[7]
    a = score_run(c8, _ok("model_output", "The search returned an EMPTY list."))
    assert a["typeCorrect"] and a["keywordHit"] and a["matchedKeyword"] == "empty"
    b = score_run(c8, _ok("prompt", "The tone was off."))
    assert not b["typeCorrect"] and not b["keywordHit"]


def test_score_run_error_is_a_miss():
    s = score_run(CASES[0], {"ok": False, "error": "HTTP 402"})
    assert s["error"] == "HTTP 402" and not s["typeCorrect"] and s["gotType"] is None


def _fake_cases():
    return [{"id": 1, "title": "A", "expectedType": "prompt", "acceptableTypes": ["prompt"], "rootCauseKeywords": ["x"]},
            {"id": 2, "title": "B", "expectedType": "workflow", "acceptableTypes": ["workflow", "prompt"], "rootCauseKeywords": ["y"]}]


def test_summarize_and_report_on_synthetic_data_not_real_model_output():
    cs = _fake_cases()
    run = lambda t1, t2: [score_run(cs[0], _ok(t1, "has x", {"a": 1})), score_run(cs[1], _ok(t2, "nothing"))]
    runs = [run("prompt", "workflow"), run("prompt", "tool_call"), run("tool_call", "prompt")]
    s = summarize(cs, runs)
    assert [p["typeCorrect"] for p in s["perRun"]] == [2, 1, 1]
    assert s["stableCorrect"] == 0 and s["consistentCases"] == 0 and len(s["misses"]) == 2
    assert s["toolCalls"] == {"valid": 3, "none": 3, "invalid": 0}
    md = render_markdown(s, {"date": "2000-01-01", "url": "http://test", "model": "stub"})
    assert "| 1 | 2/2 |" in md and "Correct in **all** 3 runs: **0/2**" in md and "## Misses" in md


def test_errored_run_breaks_consistency():
    cs = _fake_cases()[:1]
    s = summarize(cs, [[score_run(cs[0], _ok("prompt", "x"))], [score_run(cs[0], {"ok": False, "error": "boom"})]])
    assert s["consistentCases"] == 0 and s["perRun"][1]["errors"] == 1


def test_update_readme_replaces_only_the_marked_block(tmp_path):
    cs = _fake_cases()
    s = summarize(cs, [[score_run(cs[0], _ok("prompt", "x")), score_run(cs[1], _ok("workflow", "y"))]])
    readme = tmp_path / "README.md"
    readme.write_text(f"before\n{README_START}\nTO FILL AFTER RUN\n{README_END}\nafter\n", encoding="utf-8")
    assert update_readme(readme, s, {"date": "2000-01-01", "model": "stub"})
    out = readme.read_text(encoding="utf-8")
    assert out.startswith("before\n") and out.endswith("after\n")
    assert "TO FILL" not in out and "**2/2**" in out
    (tmp_path / "x.md").write_text("no markers", encoding="utf-8")
    assert update_readme(tmp_path / "x.md", s, {"date": "d"}) is False
