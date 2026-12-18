const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { toolCallStatus, scoreRun, summarize, renderMarkdown } = require("../evals/score");
const { FAILURE_TYPES } = require("../lib/validate");

const file = JSON.parse(fs.readFileSync(path.join(__dirname, "..", "evals", "cases.json"), "utf8"));

test("cases.json: 12 well-formed cases with valid types, keywords and a usable input", () => {
  assert.equal(file.cases.length, 12);
  assert.deepEqual(file.cases.map((c) => c.id), [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12]);
  for (const c of file.cases) {
    assert.ok(FAILURE_TYPES.includes(c.expectedType), "type " + c.id);
    assert.ok(c.acceptableTypes.includes(c.expectedType));
    c.acceptableTypes.forEach((t) => assert.ok(FAILURE_TYPES.includes(t)));
    assert.ok(c.rootCauseKeywords.length > 0, "keywords " + c.id);
    assert.ok(c.input.objective.trim(), "objective " + c.id);
    const evidence = ["modelResponse", "toolCall", "toolOutput", "errorMessage"].some((k) => c.input[k].trim());
    assert.ok(evidence, "case " + c.id + " would be rejected by the API for having no evidence");
    for (const v of Object.values(c.input)) assert.notEqual(v.trim(), "(empty)");
  }
});

test("cases.json: two cases per failure type, as described in EVAL_CASES.md", () => {
  const counts = {};
  file.cases.forEach((c) => { counts[c.expectedType] = (counts[c.expectedType] || 0) + 1; });
  assert.deepEqual(counts, { tool_call: 2, json_format: 2, prompt: 2, missing_context: 2, model_output: 2, workflow: 2 });
});

test("toolCallStatus", () => {
  assert.equal(toolCallStatus(null), "none");
  assert.equal(toolCallStatus(undefined), "none");
  assert.equal(toolCallStatus("null"), "none");
  assert.equal(toolCallStatus({ a: 1 }), "valid");
  assert.equal(toolCallStatus([{ a: 1 }]), "valid");
  assert.equal(toolCallStatus('{"a":1}'), "valid");
  assert.equal(toolCallStatus("{'a':1}"), "invalid");
  assert.equal(toolCallStatus(42), "invalid");
});

const c8 = file.cases.find((c) => c.id === 8);
const okResp = (type, rc, tc = null) => ({ ok: true, diagnosis: { failure_type: type, root_cause: rc, corrected_tool_call: tc } });

test("scoreRun: also-acceptable type counts as correct, keyword match is case-insensitive", () => {
  const a = scoreRun(c8, okResp("model_output", "The search returned an EMPTY list."));
  assert.equal(a.typeCorrect, true);
  assert.equal(a.keywordHit, true);
  assert.equal(a.matchedKeyword, "empty");
  const b = scoreRun(c8, okResp("prompt", "The tone was off."));
  assert.equal(b.typeCorrect, false);
  assert.equal(b.keywordHit, false);
});

test("scoreRun: API errors are misses and carry the error", () => {
  const s = scoreRun(c8, { ok: false, error: "HTTP 402" });
  assert.equal(s.typeCorrect, false);
  assert.equal(s.error, "HTTP 402");
  assert.equal(s.gotType, null);
});

test("summarize + renderMarkdown on a small synthetic example (not real model output)", () => {
  const cases = [
    { id: 1, title: "A", expectedType: "prompt", acceptableTypes: ["prompt"], rootCauseKeywords: ["x"] },
    { id: 2, title: "B", expectedType: "workflow", acceptableTypes: ["workflow", "prompt"], rootCauseKeywords: ["y"] },
  ];
  const run = (t1, t2) => [
    scoreRun(cases[0], okResp(t1, "has x", { a: 1 })),
    scoreRun(cases[1], okResp(t2, "nothing", null)),
  ];
  const runs = [run("prompt", "workflow"), run("prompt", "tool_call"), run("tool_call", "prompt")];
  const sum = summarize(cases, runs);
  assert.deepEqual(sum.perRun.map((p) => p.typeCorrect), [2, 1, 1]);
  assert.equal(sum.stableCorrect, 0);
  assert.equal(sum.consistentCases, 0);
  assert.deepEqual(sum.toolCalls, { valid: 3, none: 3, invalid: 0 });
  assert.equal(sum.misses.length, 2);

  const md = renderMarkdown(sum, { date: "2000-01-01", url: "http://test", model: "stub" });
  assert.match(md, /\| 1 \| 2\/2 \|/);
  assert.match(md, /Correct in \*\*all\*\* 3 runs: \*\*0\/2\*\*/);
  assert.match(md, /## Misses/);
});

test("summarize: an errored run breaks consistency", () => {
  const cases = [{ id: 1, title: "A", expectedType: "prompt", acceptableTypes: ["prompt"], rootCauseKeywords: ["x"] }];
  const runs = [[scoreRun(cases[0], okResp("prompt", "x"))], [scoreRun(cases[0], { ok: false, error: "boom" })]];
  const sum = summarize(cases, runs);
  assert.equal(sum.consistentCases, 0);
  assert.equal(sum.perRun[1].errors, 1);
});
