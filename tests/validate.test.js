const test = require("node:test");
const assert = require("node:assert/strict");
const {
  ModelOutputError,
  stripTrailingCommas,
  parseModelJson,
  normalizeDiagnosis,
  parseDiagnosis,
} = require("../lib/validate");

const good = {
  issue: "Whitespace in order_id",
  failure_type: "tool_call",
  root_cause: "order_id has leading and trailing spaces.",
  problematic_step: "arguments.order_id",
  confidence: "high",
  improved_prompt: "Trim IDs.",
  corrected_tool_call: { tool: "get_order_status", arguments: { order_id: "ORD-10482" } },
  next_steps: ["Trim", "Retest", "Add a test"],
};

test("parses plain JSON", () => {
  assert.deepEqual(parseModelJson(JSON.stringify(good)), good);
});

test("parses markdown-fenced JSON (```json and bare ```)", () => {
  assert.deepEqual(parseModelJson("```json\n" + JSON.stringify(good) + "\n```"), good);
  assert.deepEqual(parseModelJson("```\n" + JSON.stringify(good) + "\n```"), good);
});

test("parses JSON surrounded by chatter", () => {
  const txt = "Sure! Here is the diagnosis:\n" + JSON.stringify(good) + "\nHope this helps {really}.";
  assert.deepEqual(parseModelJson(txt), good);
});

test("repairs trailing commas, but not commas inside strings", () => {
  const txt = '{"issue": "a, }", "root_cause": "x", "next_steps": ["one", "two",],}';
  const v = parseModelJson(txt);
  assert.equal(v.issue, "a, }");
  assert.deepEqual(v.next_steps, ["one", "two"]);
  assert.equal(stripTrailingCommas('{"a": "x,]"}'), '{"a": "x,]"}');
});

test("braces inside strings do not break object extraction", () => {
  const txt = 'note {"issue": "uses } brace", "root_cause": "r"} trailing';
  assert.equal(parseModelJson(txt).issue, "uses } brace");
});

test("non-JSON output throws ModelOutputError", () => {
  for (const bad of ["I cannot help with that.", "", "   ", null, undefined, "{not json", "[1,2,3]"]) {
    assert.throws(() => parseModelJson(bad), ModelOutputError, String(bad));
  }
});

test("a fully valid diagnosis passes with no warnings", () => {
  const { diagnosis, warnings } = normalizeDiagnosis(good);
  assert.deepEqual(warnings, []);
  assert.equal(diagnosis.failure_type, "tool_call");
  assert.equal(diagnosis.confidence, "high");
  assert.deepEqual(diagnosis.corrected_tool_call, good.corrected_tool_call);
});

test("unknown failure_type falls back to workflow with a warning; casing is normalized", () => {
  const a = normalizeDiagnosis({ ...good, failure_type: "hallucination" });
  assert.equal(a.diagnosis.failure_type, "workflow");
  assert.match(a.warnings[0], /Unknown failure_type "hallucination"/);

  const b = normalizeDiagnosis({ ...good, failure_type: "  JSON_FORMAT " });
  assert.equal(b.diagnosis.failure_type, "json_format");
  assert.deepEqual(b.warnings, []);
});

test("invalid or missing confidence defaults to low (not an inflated value)", () => {
  assert.equal(normalizeDiagnosis({ ...good, confidence: "certain" }).diagnosis.confidence, "low");
  const { confidence, ...rest } = good;
  assert.equal(normalizeDiagnosis(rest).diagnosis.confidence, "low");
});

test("missing fields get safe defaults and warnings", () => {
  const { diagnosis, warnings } = normalizeDiagnosis({ root_cause: "Only a cause." });
  assert.equal(diagnosis.issue, "Agent failure");
  assert.equal(diagnosis.problematic_step, "Not identified");
  assert.equal(diagnosis.improved_prompt, "");
  assert.equal(diagnosis.corrected_tool_call, null);
  assert.equal(diagnosis.next_steps.length, 1);
  assert.ok(warnings.length >= 4);
});

test("object with neither issue nor root_cause is rejected", () => {
  assert.throws(() => normalizeDiagnosis({ failure_type: "prompt" }), ModelOutputError);
  assert.throws(() => normalizeDiagnosis(null), ModelOutputError);
  assert.throws(() => normalizeDiagnosis([good]), ModelOutputError);
});

test("corrected_tool_call: JSON string is parsed, 'null'/empty become null, garbage is kept as text with a warning", () => {
  const parsed = normalizeDiagnosis({ ...good, corrected_tool_call: '{"tool":"x","arguments":{},}' });
  assert.deepEqual(parsed.diagnosis.corrected_tool_call, { tool: "x", arguments: {} });

  for (const v of ["null", "NULL", "", "  ", undefined, null]) {
    assert.equal(normalizeDiagnosis({ ...good, corrected_tool_call: v }).diagnosis.corrected_tool_call, null, String(v));
  }

  const garbage = normalizeDiagnosis({ ...good, corrected_tool_call: "call send_email()" });
  assert.equal(garbage.diagnosis.corrected_tool_call, "call send_email()");
  assert.match(garbage.warnings.join(" "), /not valid JSON/);
});

test("next_steps: string becomes a one-item list, junk is dropped, list is capped at 8", () => {
  assert.deepEqual(normalizeDiagnosis({ ...good, next_steps: "Do X" }).diagnosis.next_steps, ["Do X"]);
  assert.deepEqual(normalizeDiagnosis({ ...good, next_steps: ["a", "", "  ", "b"] }).diagnosis.next_steps, ["a", "b"]);
  const many = Array.from({ length: 12 }, (_, i) => "s" + i);
  assert.equal(normalizeDiagnosis({ ...good, next_steps: many }).diagnosis.next_steps.length, 8);
});

test("parseDiagnosis combines parse + normalize on messy real-world output", () => {
  const messy = "```json\n" + JSON.stringify({ ...good, confidence: "HIGH" }).replace(/}$/, ",}") + "\n```";
  const { diagnosis, warnings } = parseDiagnosis(messy);
  assert.equal(diagnosis.confidence, "high");
  assert.deepEqual(warnings, []);
});
