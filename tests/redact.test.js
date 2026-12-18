const test = require("node:test");
const assert = require("node:assert/strict");
const { redactText, redactFields } = require("../lib/redact");

const red = (s) => redactText(s).text;

test("masks sk- style API keys", () => {
  const out = red("key=sk-proj-AbCdEf1234567890XyZ and more");
  assert.ok(!out.includes("AbCdEf1234567890"));
  assert.match(out, /\[REDACTED_API_KEY\]/);
});

test("masks BharatCode bc_live_ keys", () => {
  const out = red("Authorization uses bc_live_a1b2c3d4e5f6g7h8");
  assert.ok(!out.includes("a1b2c3d4"));
  assert.match(out, /\[REDACTED_API_KEY\]/);
});

test("masks Bearer tokens but keeps the word Bearer", () => {
  const out = red("Authorization: Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.abc.def");
  assert.match(out, /Bearer \[REDACTED_TOKEN\]/);
  assert.ok(!out.includes("eyJhbGci"));
});

test("masks AWS access key ids and secret keys", () => {
  const out = red("AKIAIOSFODNN7EXAMPLE\naws_secret_access_key = wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY");
  assert.match(out, /\[REDACTED_AWS_KEY\]/);
  assert.match(out, /aws_secret_access_key = \[REDACTED_SECRET\]/);
  assert.ok(!out.includes("wJalrXUtnFEMI"));
});

test("masks password=... in plain text and inside JSON without breaking the JSON", () => {
  assert.equal(red("db password=hunter2 ok"), "db password=[REDACTED_SECRET] ok");
  const json = red('{"user": "ravi", "password": "hunter2", "n": 1}');
  assert.deepEqual(JSON.parse(json), { user: "ravi", password: "[REDACTED_SECRET]", n: 1 });
});

test("masks email addresses", () => {
  const out = red("Email the invoice to priya@example.com and cc a.b+c@mail.co.in please");
  assert.equal(out, "Email the invoice to [REDACTED_EMAIL] and cc [REDACTED_EMAIL] please");
});

test("masks phone numbers (+91, 10-digit Indian mobile, US style)", () => {
  assert.equal(red("call +91 98765 43210 now"), "call [REDACTED_PHONE] now");
  assert.equal(red("mobile 9876543210"), "mobile [REDACTED_PHONE]");
  assert.equal(red("tel 415-555-0132"), "tel [REDACTED_PHONE]");
});

test("masks PEM private key blocks", () => {
  const out = red("x\n-----BEGIN RSA PRIVATE KEY-----\nMIIEabc\n-----END RSA PRIVATE KEY-----\ny");
  assert.equal(out, "x\n[REDACTED_PRIVATE_KEY]\ny");
});

test("FALSE POSITIVES: ordinary agent text is left unchanged", () => {
  const samples = [
    "Look up the status of order ORD-10482 for a customer.",
    '{"tool": "issue_refund", "arguments": {"order_id": "ORD-5531", "amount": 1200}}',
    "Create a ticket on 2026-11-16 for SKU-88, price 54990 INR, qty 2.",
    "The password field is required but the tool does not validate it.",
    "Send the Authorization header as Bearer authentication, not Basic.",
    "max_tokens: 8000 and temperature: 0.2",
    "A task-driven sk-learn style variable name like sk-x is short.",
    "Version 1.2.3 released at 12:30, ticket #12345678",
  ];
  for (const s of samples) {
    const r = redactText(s);
    assert.equal(r.text, s, "should not change: " + s);
    assert.deepEqual(r.counts, {});
  }
});

test("redactFields reports counts and applied flag; untouched input reports applied=false", () => {
  const a = redactFields({ objective: "mail a@b.com", toolCall: "password=x1", notes: "clean" });
  assert.equal(a.summary.applied, true);
  assert.equal(a.summary.total, 2);
  assert.equal(a.summary.counts.email, 1);
  assert.equal(a.summary.counts.secret_value, 1);
  assert.equal(a.fields.notes, "clean");

  const b = redactFields({ objective: "nothing secret here" });
  assert.deepEqual(b.summary, { applied: false, total: 0, counts: {} });
});

test("non-string input is treated as empty", () => {
  assert.deepEqual(redactText(undefined), { text: "", counts: {} });
});

test("FALSE POSITIVE: a schema/object value after a secret-looking key does not break the JSON", () => {
  const schema = '{"properties": {"password": {"type": "string"}, "api_key": ["a"]}}';
  const r = redactText(schema);
  assert.equal(r.text, schema);
  assert.deepEqual(r.counts, {});
});
