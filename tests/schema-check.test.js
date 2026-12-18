const test = require("node:test");
const assert = require("node:assert/strict");
const { verifyToolCall } = require("../lib/schema-check");

const schema = JSON.stringify({
  type: "object",
  required: ["order_id"],
  properties: { order_id: { type: "string", pattern: "^ORD-\\d+$" }, qty: { type: "integer", minimum: 1 } },
  additionalProperties: false,
});

test("passes a correct call; checks the arguments part of {tool, arguments}", () => {
  const r = verifyToolCall(schema, { tool: "get_order_status", arguments: { order_id: "ORD-10482" } });
  assert.equal(r.status, "pass");
  assert.equal(r.checked, "arguments");
  assert.deepEqual(r.errors, []);
});

test("fails the stray-whitespace argument via the pattern, with a readable error", () => {
  const r = verifyToolCall(schema, { tool: "x", arguments: { order_id: " ORD-10482 " } });
  assert.equal(r.status, "fail");
  assert.match(r.errors[0], /\$\.order_id: " ORD-10482 " does not match pattern/);
});

test("reports missing required, wrong type, below minimum and unexpected property", () => {
  const r = verifyToolCall(schema, { arguments: { qty: "2", extra: 1 } });
  const text = r.errors.join("\n");
  assert.match(text, /missing required property "order_id"/);
  assert.match(text, /\$\.qty: expected integer, got string/);
  assert.match(text, /unexpected property "extra"/);
  assert.equal(verifyToolCall(schema, { arguments: { order_id: "ORD-1", qty: 0 } }).errors[0], "$.qty: 0 is less than 1");
});

test("enum, array items and anyOf/oneOf", () => {
  const s = JSON.stringify({ type: "object", properties: {
    priority: { enum: ["low", "high"] },
    tags: { type: "array", items: { type: "string" }, maxItems: 2 },
    id: { oneOf: [{ type: "string" }, { type: "integer" }] },
  } });
  assert.equal(verifyToolCall(s, { arguments: { priority: "high", tags: ["a"], id: 5 } }).status, "pass");
  const bad = verifyToolCall(s, { arguments: { priority: "urgent", tags: ["a", 2, "c"], id: 1.5 } }).errors.join("\n");
  assert.match(bad, /priority: must be one of/);
  assert.match(bad, /tags\[1\]: expected string, got number/);
  assert.match(bad, /tags: more than 2 items/);
  assert.match(bad, /id: must match exactly one/);
});

test("accepts a whole tool definition (OpenAI and Anthropic style) and unwraps the schema", () => {
  const oa = JSON.stringify({ type: "function", function: { name: "t", parameters: JSON.parse(schema) } });
  const an = JSON.stringify({ name: "t", input_schema: JSON.parse(schema) });
  for (const def of [oa, an]) {
    assert.equal(verifyToolCall(def, { arguments: { order_id: "ORD-1" } }).status, "pass");
    assert.equal(verifyToolCall(def, { arguments: { order_id: "bad" } }).status, "fail");
  }
});

test("arguments given as a JSON string are parsed; a flat call without 'arguments' is checked whole", () => {
  assert.equal(verifyToolCall(schema, { arguments: '{"order_id":"ORD-9"}' }).status, "pass");
  const flat = verifyToolCall(schema, { order_id: "ORD-9" });
  assert.equal(flat.status, "pass");
  assert.equal(flat.checked, "whole call");
});

test("the corrected call can be a JSON string", () => {
  assert.equal(verifyToolCall(schema, '{"arguments":{"order_id":"ORD-3"}}').status, "pass");
});

test("unsupported keywords are reported instead of silently passing", () => {
  const s = JSON.stringify({ type: "object", properties: { when: { type: "string", format: "date" }, a: { $ref: "#/x" } } });
  const r = verifyToolCall(s, { arguments: { when: "not a date", a: 1 } });
  assert.equal(r.status, "pass");
  assert.deepEqual(r.ignoredKeywords, ["$ref", "format"]);
});

test("skipped / schema_invalid / no_tool_call states", () => {
  assert.equal(verifyToolCall("", { arguments: {} }).status, "skipped");
  assert.equal(verifyToolCall(undefined, { arguments: {} }).status, "skipped");
  assert.equal(verifyToolCall("{not json", { arguments: {} }).status, "schema_invalid");
  assert.equal(verifyToolCall("[1,2]", { arguments: {} }).status, "schema_invalid");
  assert.equal(verifyToolCall(schema, null).status, "no_tool_call");
  assert.equal(verifyToolCall(schema, "call send_email()").status, "no_tool_call");
});

test("an invalid regex in the schema does not crash; it is reported as ignored", () => {
  const s = JSON.stringify({ type: "object", properties: { a: { type: "string", pattern: "(" } } });
  const r = verifyToolCall(s, { arguments: { a: "x" } });
  assert.equal(r.status, "pass");
  assert.deepEqual(r.ignoredKeywords, ["pattern"]);
});
