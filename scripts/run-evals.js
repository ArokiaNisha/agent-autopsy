#!/usr/bin/env node
/**
 * Run the 12 eval cases against a running /api/debug endpoint.
 *
 *   node scripts/run-evals.js --url http://localhost:3000/api/debug
 *   node scripts/run-evals.js --url https://agent-autopsy-gamma.vercel.app/api/debug --runs 3
 *
 * Options:
 *   --url <endpoint>    default http://localhost:3000/api/debug
 *   --runs <n>          runs per case, default 3
 *   --delay-ms <ms>     pause between requests, default 7000 (the API allows 10 requests/min per IP by default)
 *   --only 1,5,9        run only these case ids
 *   --cases <file>      default evals/cases.json
 *   --out-dir <dir>     where to write results.json and RESULTS.md, default evals/
 *
 * It makes REAL model calls (one per case per run) and uses your BharatCode quota.
 * It never prints or needs your API key: the key stays on the server.
 */
const fs = require("node:fs");
const path = require("node:path");
const { scoreRun, summarize, renderMarkdown } = require("../evals/score");

function parseArgs(argv) {
  const o = { url: "http://localhost:3000/api/debug", runs: 3, delayMs: 7000, only: null, cases: null, outDir: null };
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    const next = () => argv[++i];
    if (a === "--url") o.url = next();
    else if (a === "--runs") o.runs = Number(next());
    else if (a === "--delay-ms") o.delayMs = Number(next());
    else if (a === "--only") o.only = next().split(",").map(Number);
    else if (a === "--cases") o.cases = next();
    else if (a === "--out-dir") o.outDir = next();
    else if (a === "--help" || a === "-h") o.help = true;
    else throw new Error("Unknown option: " + a);
  }
  if (!Number.isInteger(o.runs) || o.runs < 1) throw new Error("--runs must be a positive integer");
  if (!Number.isFinite(o.delayMs) || o.delayMs < 0) throw new Error("--delay-ms must be >= 0");
  return o;
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function callApi(url, input) {
  for (let attempt = 1; attempt <= 3; attempt++) {
    let res;
    try {
      res = await fetch(url, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(input),
        signal: AbortSignal.timeout(70000),
      });
    } catch (e) {
      return { ok: false, error: "network: " + (e.message || e) };
    }
    let data = null;
    try { data = await res.json(); } catch (_) { /* not JSON */ }
    if (res.status === 429 && attempt < 3) {
      console.log("    rate limited, waiting 65s...");
      await sleep(65000);
      continue;
    }
    if (!res.ok || !data || !data.diagnosis) {
      return { ok: false, error: (data && data.error) || "HTTP " + res.status };
    }
    return { ok: true, diagnosis: data.diagnosis, model: data.model, warnings: data.warnings || [], attempts: data.attempts || 1 };
  }
  return { ok: false, error: "gave up after rate limiting" };
}

async function main() {
  const opts = parseArgs(process.argv.slice(2));
  if (opts.help) {
    console.log(fs.readFileSync(__filename, "utf8").split("*/")[0]);
    return;
  }
  const root = path.join(__dirname, "..");
  const casesFile = opts.cases || path.join(root, "evals", "cases.json");
  const outDir = opts.outDir || path.join(root, "evals");
  let cases = JSON.parse(fs.readFileSync(casesFile, "utf8")).cases;
  if (opts.only) cases = cases.filter((c) => opts.only.includes(c.id));
  if (cases.length === 0) throw new Error("No cases selected.");

  const total = cases.length * opts.runs;
  console.log(`Running ${cases.length} cases x ${opts.runs} runs = ${total} real model calls against ${opts.url}`);
  console.log(`Estimated time: about ${Math.ceil((total * (opts.delayMs + 15000)) / 60000)} minutes\n`);

  const runs = [];
  const raw = [];
  let model = null;
  let done = 0;
  for (let r = 0; r < opts.runs; r++) {
    const scored = [];
    const rawRun = [];
    for (const c of cases) {
      done++;
      const resp = await callApi(opts.url, c.input);
      if (resp.model) model = resp.model;
      const s = scoreRun(c, resp);
      scored.push(s);
      rawRun.push({ caseId: c.id, response: resp, score: s });
      const mark = s.error ? "ERROR " + s.error : `${s.gotType} ${s.typeCorrect ? "OK" : "MISS (expected " + c.expectedType + ")"}`;
      console.log(`[${done}/${total}] run ${r + 1} case ${c.id}: ${mark}`);
      if (done < total) await sleep(opts.delayMs);
    }
    runs.push(scored);
    raw.push(rawRun);
  }

  const summary = summarize(cases, runs);
  const errs = summary.perRun.reduce((a, p) => a + p.errors, 0);
  if (errs === total) {
    // Do not overwrite earlier real results with an all-errors report.
    console.error("\nEvery call failed, so no result files were written. Check the URL, the API key and your BharatCode plan, then re-run.");
    process.exit(1);
  }
  const meta = { date: new Date().toISOString().slice(0, 10), url: opts.url, model };
  fs.mkdirSync(outDir, { recursive: true });
  fs.writeFileSync(path.join(outDir, "results.json"), JSON.stringify({ meta, summary, runs: raw }, null, 2) + "\n");
  fs.writeFileSync(path.join(outDir, "RESULTS.md"), renderMarkdown(summary, meta));

  console.log("\nFailure-type accuracy per run: " + summary.perRun.map((p) => `${p.typeCorrect}/${summary.totalCases}`).join(", "));
  console.log(`Correct in all runs: ${summary.stableCorrect}/${summary.totalCases}. Consistent: ${summary.consistentCases}/${summary.totalCases}.`);
  console.log("Wrote " + path.join(outDir, "results.json") + " and " + path.join(outDir, "RESULTS.md"));
  if (errs > 0) {
    console.error(`\nWarning: ${errs} of ${total} calls failed. They are counted as misses. Fix the cause and re-run before quoting numbers.`);
  }
}

main().catch((e) => {
  console.error("Error: " + e.message);
  process.exit(1);
});
