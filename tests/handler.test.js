const test = require("node:test");
const assert = require("node:assert/strict");
const handler = require("../api/debug");

const goodDiagnosis = {
  issue: "Whitespace in order_id",
  failure_type: "tool_call",
  root_cause: "order_id has stray spaces.",
  problematic_step: "arguments.order_id",
  confidence: "high",
  improved_prompt: "Trim IDs.",
  corrected_tool_call: { tool: "get_order_status", arguments: { order_id: "ORD-10482" } },
  next_steps: ["Trim", "Retest", "Add a test"],
};

const modelReply = (content) => ({ ok: true, status: 200, json: async () => ({ model: "stub-model", choices: [{ message: { content } }] }) });
const httpError = (status, message) => ({ ok: false, status, json: async () => ({ error: { message } }) });

function mkRes() {
  const r = { code: 200, headers: {}, body: null };
  r.setHeader = (k, v) => { r.headers[k] = v; };
  r.status = (c) => { r.code = c; return r; };
  r.json = (b) => { r.body = b; return r; };
  r.end = () => r;
  return r;
}

const input = {
  objective: "Look up order ORD-10482",
  toolCall: '{"tool":"get_order_status","arguments":{"order_id":" ORD-10482 "}}',
  errorMessage: "ORDER_NOT_FOUND",
};

let n = 0;
async function call(body, fetchImpl) {
  const realFetch = global.fetch;
  const calls = [];
  global.fetch = async (url, init) => {
    calls.push({ url, init, body: JSON.parse(init.body) });
    return fetchImpl(calls.length);
  };
  try {
    const res = mkRes();
    await handler({ method: "POST", headers: { origin: "https://x.github.io" }, socket: { remoteAddress: "10.0.0." + (++n) }, body }, res);
    return { res, calls };
  } finally {
    global.fetch = realFetch;
  }
}

test.beforeEach(() => { process.env.BHARATCODE_API_KEY = "test-key-not-real"; });

test("happy path: returns diagnosis, attempts=1, no warnings", async () => {
  const { res, calls } = await call(input, () => modelReply(JSON.stringify(goodDiagnosis)));
  assert.equal(res.code, 200);
  assert.equal(calls.length, 1);
  assert.equal(res.body.attempts, 1);
  assert.deepEqual(res.body.warnings, []);
  assert.equal(res.body.diagnosis.failure_type, "tool_call");
  assert.equal(res.body.redaction.applied, false);
});

test("secrets, emails and phones are redacted BEFORE the model call, and the response says so", async () => {
  const dirty = {
    ...input,
    objective: "Email the invoice to priya@example.com, phone +91 98765 43210",
    systemPrompt: "Use key sk-proj-AbCdEf1234567890XyZ and password=hunter2",
  };
  const { res, calls } = await call(dirty, () => modelReply(JSON.stringify(goodDiagnosis)));
  const sent = JSON.stringify(calls[0].body.messages);
  for (const secret of ["priya@example.com", "98765 43210", "AbCdEf1234567890", "hunter2"]) {
    assert.ok(!sent.includes(secret), "leaked to model: " + secret);
  }
  assert.match(sent, /REDACTED_EMAIL/);
  assert.equal(res.body.redaction.applied, true);
  assert.equal(res.body.redaction.counts.email, 1);
  assert.equal(res.body.redaction.counts.phone, 1);
  assert.equal(res.body.redaction.counts.api_key, 1);
  assert.equal(res.body.redaction.counts.secret_value, 1);
});

test("fenced JSON with trailing comma and a wrong enum is repaired without a retry", async () => {
  const messy = "```json\n" + JSON.stringify({ ...goodDiagnosis, failure_type: "weird" }).replace(/}$/, ",}") + "\n```";
  const { res, calls } = await call(input, () => modelReply(messy));
  assert.equal(res.code, 200);
  assert.equal(calls.length, 1);
  assert.equal(res.body.diagnosis.failure_type, "workflow");
  assert.match(res.body.warnings[0], /Unknown failure_type/);
});

test("non-JSON first answer -> exactly one retry that includes the correction -> success", async () => {
  const { res, calls } = await call(input, (k) =>
    k === 1 ? modelReply("Sorry, here is a long essay with no JSON.") : modelReply(JSON.stringify(goodDiagnosis))
  );
  assert.equal(res.code, 200);
  assert.equal(calls.length, 2);
  assert.equal(res.body.attempts, 2);
  const retryMsgs = calls[1].body.messages;
  assert.equal(retryMsgs.at(-2).role, "assistant");
  assert.match(retryMsgs.at(-1).content, /ONLY the single JSON object/);
});

test("non-JSON twice -> 502 with a clear error and no third call", async () => {
  const { res, calls } = await call(input, () => modelReply("still not json"));
  assert.equal(res.code, 502);
  assert.equal(calls.length, 2);
  assert.match(res.body.error, /did not return a usable diagnosis after a retry/);
});

test("empty model content (e.g. all tokens spent on reasoning) is retried too", async () => {
  const { res, calls } = await call(input, (k) => (k === 1 ? modelReply(null) : modelReply(JSON.stringify(goodDiagnosis))));
  assert.equal(res.code, 200);
  assert.equal(calls.length, 2);
});

test("upstream HTTP errors are mapped and NOT retried (402, 401)", async () => {
  let r = await call(input, () => httpError(402, "Need a plan"));
  assert.equal(r.res.code, 502);
  assert.equal(r.calls.length, 1);
  assert.match(r.res.body.error, /402/);
  assert.match(r.res.body.error, /Need a plan/);

  r = await call(input, () => httpError(401, "bad"));
  assert.match(r.res.body.error, /401/);
});

test("input validation: missing objective, no evidence, too long, wrong type", async () => {
  const never = () => { throw new Error("fetch must not be called"); };
  assert.equal((await call({ toolCall: "x" }, never)).res.code, 400);
  assert.equal((await call({ objective: "x" }, never)).res.code, 400);
  assert.equal((await call({ ...input, notes: "a".repeat(9000) }, never)).res.code, 413);
  assert.equal((await call({ ...input, notes: 5 }, never)).res.code, 400);
});

test("missing API key -> 500 without calling the model", async () => {
  delete process.env.BHARATCODE_API_KEY;
  const { res, calls } = await call(input, () => { throw new Error("must not be called"); });
  assert.equal(res.code, 500);
  assert.equal(calls.length, 0);
});

test("the API key is never present in any response body", async () => {
  const { res } = await call(input, () => modelReply(JSON.stringify(goodDiagnosis)));
  assert.ok(!JSON.stringify(res.body).includes("test-key-not-real"));
});

test("verify-fix: a pasted tool schema checks the corrected tool call (pass), and the schema is sent to the model", async () => {
  const toolSchema = JSON.stringify({ type: "object", required: ["order_id"], properties: { order_id: { type: "string", pattern: "^ORD-\\d+$" } } });
  const { res, calls } = await call({ ...input, toolSchema }, () => modelReply(JSON.stringify({ ...goodDiagnosis, corrected_tool_call: { tool: "t", arguments: { order_id: "ORD-10482" } } })));
  assert.equal(res.body.verification.status, "pass");
  assert.match(JSON.stringify(calls[0].body.messages), /TOOL SCHEMA/);
});

test("verify-fix: a corrected call that violates the schema is reported as fail", async () => {
  const toolSchema = JSON.stringify({ type: "object", required: ["order_id"], properties: { order_id: { type: "string", pattern: "^ORD-\\d+$" } } });
  const { res } = await call({ ...input, toolSchema }, () => modelReply(JSON.stringify({ ...goodDiagnosis, corrected_tool_call: { tool: "t", arguments: { order_id: " ORD-10482 " } } })));
  assert.equal(res.code, 200);
  assert.equal(res.body.verification.status, "fail");
  assert.match(res.body.verification.errors[0], /order_id/);
});

test("verify-fix: no schema pasted -> skipped", async () => {
  const { res } = await call(input, () => modelReply(JSON.stringify(goodDiagnosis)));
  assert.equal(res.body.verification.status, "skipped");
});

test("CORS: ALLOWED_ORIGINS matches case-insensitively and ignores a trailing slash", async () => {
  process.env.ALLOWED_ORIGINS = "https://ArokiaNisha.github.io/";
  try {
    const res = mkRes();
    await handler({ method: "OPTIONS", headers: { origin: "https://arokianisha.github.io" }, socket: {}, body: {} }, res);
    assert.equal(res.headers["Access-Control-Allow-Origin"], "https://arokianisha.github.io");
    const other = mkRes();
    await handler({ method: "OPTIONS", headers: { origin: "https://evil.example" }, socket: {}, body: {} }, other);
    assert.equal(other.headers["Access-Control-Allow-Origin"], undefined);
  } finally {
    delete process.env.ALLOWED_ORIGINS;
  }
});
