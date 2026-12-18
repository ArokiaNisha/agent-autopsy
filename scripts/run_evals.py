#!/usr/bin/env python3
"""Run the 12 eval cases against a running /api/debug endpoint.

  python scripts/run_evals.py --url http://localhost:3000/api/debug
  python scripts/run_evals.py --url https://agent-autopsy-gamma.vercel.app/api/debug --runs 3

It makes REAL model calls (one per case per run) and uses your LLM provider quota.
It never needs your API key: the key stays on the server.
On success it writes evals/results.json and evals/RESULTS.md and fills the table in README.md.
Nothing is written if every call fails.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import date
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from evals.score import render_markdown, score_run, summarize, update_readme  # noqa: E402


def call_api(client: httpx.Client, url: str, payload: dict) -> dict:
    for attempt in (1, 2, 3):
        try:
            r = client.post(url, json=payload, timeout=70)
        except httpx.HTTPError as e:
            return {"ok": False, "error": f"network: {e}"}
        try:
            data = r.json()
        except ValueError:
            data = None
        if r.status_code in (429, 500, 502, 503, 504) and attempt < 3:
            wait = 65 if r.status_code == 429 else 8 * attempt
            print(f"    HTTP {r.status_code}, retrying in {wait}s...")
            time.sleep(wait)
            continue
        if r.status_code != 200 or not isinstance(data, dict) or "diagnosis" not in data:
            return {"ok": False, "error": (data or {}).get("error") if isinstance(data, dict) else f"HTTP {r.status_code}"}
        return {"ok": True, "diagnosis": data["diagnosis"], "model": data.get("model"),
                "warnings": data.get("warnings", []), "attempts": data.get("attempts", 1)}
    return {"ok": False, "error": "gave up after rate limiting"}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--url", default="http://localhost:3000/api/debug")
    ap.add_argument("--runs", type=int, default=3, help="runs per case (default 3)")
    ap.add_argument("--delay", type=float, default=7.0, help="seconds between requests (API allows 10/min per IP)")
    ap.add_argument("--only", help="comma separated case ids, e.g. 1,5,9")
    ap.add_argument("--cases", default=str(ROOT / "evals" / "cases.json"))
    ap.add_argument("--out-dir", default=str(ROOT / "evals"))
    ap.add_argument("--readme", default=str(ROOT / "README.md"))
    ap.add_argument("--no-readme", action="store_true", help="do not update the README table")
    a = ap.parse_args()
    if a.runs < 1 or a.delay < 0:
        ap.error("--runs must be >= 1 and --delay >= 0")

    cases = json.loads(Path(a.cases).read_text(encoding="utf-8"))["cases"]
    if a.only:
        wanted = {int(x) for x in a.only.split(",")}
        cases = [c for c in cases if c["id"] in wanted]
    if not cases:
        ap.error("no cases selected")

    total = len(cases) * a.runs
    print(f"Running {len(cases)} cases x {a.runs} runs = {total} real model calls against {a.url}")
    runs, raw, model, done = [], [], None, 0
    with httpx.Client() as client:
        for r in range(a.runs):
            scored, raw_run = [], []
            for c in cases:
                done += 1
                resp = call_api(client, a.url, c["input"])
                model = resp.get("model") or model
                s = score_run(c, resp)
                scored.append(s)
                raw_run.append({"caseId": c["id"], "response": resp, "score": s})
                mark = f"ERROR {s['error']}" if s["error"] else f"{s['gotType']} " + ("OK" if s["typeCorrect"] else f"MISS (expected {c['expectedType']})")
                print(f"[{done}/{total}] run {r + 1} case {c['id']}: {mark}")
                if done < total:
                    time.sleep(a.delay)
            runs.append(scored)
            raw.append(raw_run)

    summary = summarize(cases, runs)
    errors = sum(p["errors"] for p in summary["perRun"])
    if errors == total:
        print("\nEvery call failed, so nothing was written. Check the URL, the server API key and your provider billing/quota, then re-run.", file=sys.stderr)
        return 1
    meta = {"date": date.today().isoformat(), "url": a.url, "model": model}
    out = Path(a.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "results.json").write_text(json.dumps({"meta": meta, "summary": summary, "runs": raw}, indent=2) + "\n", encoding="utf-8")
    (out / "RESULTS.md").write_text(render_markdown(summary, meta), encoding="utf-8")
    n = summary["totalCases"]
    print("\nFailure-type accuracy per run: " + ", ".join(f"{p['typeCorrect']}/{n}" for p in summary["perRun"]))
    print(f"Correct in all runs: {summary['stableCorrect']}/{n}. Consistent: {summary['consistentCases']}/{n}.")
    if not a.no_readme:
        print("README table updated." if update_readme(Path(a.readme), summary, meta) else "README markers not found; README not changed.")
    if errors:
        print(f"\nWarning: {errors} of {total} calls failed and are counted as misses. Fix the cause and re-run before quoting numbers.", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
