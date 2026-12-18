/**
 * Secret / PII redaction.
 * Runs on the server BEFORE any pasted text is sent to the model.
 *
 * It is a best-effort filter built from simple regular expressions. It will miss
 * some secrets and may mask a few harmless strings. See "Known limitations" in the README.
 */

const PLACEHOLDER = {
  private_key: "[REDACTED_PRIVATE_KEY]",
  bearer_token: "[REDACTED_TOKEN]",
  api_key: "[REDACTED_API_KEY]",
  aws_key: "[REDACTED_AWS_KEY]",
  secret_value: "[REDACTED_SECRET]",
  email: "[REDACTED_EMAIL]",
  phone: "[REDACTED_PHONE]",
};

// Order matters: specific patterns first, broad ones (email, phone) last.
const RULES = [
  {
    type: "private_key",
    re: /-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z ]*PRIVATE KEY-----|$)/g,
    replace: () => PLACEHOLDER.private_key,
  },
  {
    // "Bearer abc123..." (needs 16+ token characters so plain words like "Bearer authentication" are kept)
    type: "bearer_token",
    re: /\b(Bearer\s+)[A-Za-z0-9._~+\/=-]{16,}/gi,
    replace: (_m, prefix) => prefix + PLACEHOLDER.bearer_token,
  },
  {
    // OpenAI-style sk-..., BharatCode bc_live_/bc_test_..., GitHub ghp_/github_pat_..., Slack xox?-...
    type: "api_key",
    re: /\b(?:sk-(?:proj-|live-|test-)?[A-Za-z0-9_-]{16,}|bc_(?:live|test)_[A-Za-z0-9]{8,}|ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|xox[abprs]-[A-Za-z0-9-]{10,})/g,
    replace: () => PLACEHOLDER.api_key,
  },
  {
    // AWS access key id, e.g. AKIAIOSFODNN7EXAMPLE
    type: "aws_key",
    re: /\b(?:AKIA|ASIA)[0-9A-Z]{16}\b/g,
    replace: () => PLACEHOLDER.aws_key,
  },
  {
    // password=..., "password": "...", aws_secret_access_key = ..., api_key: ..., access_token=...
    // The key name must be followed by = or :, so prose like "the password field is required" is kept.
    type: "secret_value",
    re: /\b((?:password|passwd|pwd|secret|client[_-]?secret|api[_-]?key|apikey|access[_-]?token|auth[_-]?token|aws[_-]?secret[_-]?access[_-]?key)["']?\s*[=:]\s*)(?![{\[])("[^"\n]*"|'[^'\n]*'|[^\s,;&}\])"']+)/gi,
    replace: (_m, prefix, value) => {
      const q = value[0] === '"' || value[0] === "'" ? value[0] : "";
      return prefix + q + PLACEHOLDER.secret_value + q;
    },
  },
  {
    type: "email",
    re: /\b[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}\b/g,
    replace: () => PLACEHOLDER.email,
  },
  {
    // International (+91 98765 43210), Indian mobile (10 digits starting 6-9), US style (415-555-0132).
    // Deliberately narrow so dates, prices and IDs like ORD-10482 or 2026-11-16 are not touched.
    type: "phone",
    re: /(?<![\w.-])(?:\+\d{1,3}[\s-]?(?:\(?\d{2,5}\)?[\s-]?)\d{3,5}[\s-]?\d{3,5}|[6-9]\d{9}|\d{3}[-.\s]\d{3}[-.\s]\d{4})(?![\w-])/g,
    replace: () => PLACEHOLDER.phone,
  },
];

/**
 * Redact one string.
 * @returns {{ text: string, counts: Record<string, number> }}
 */
function redactText(input) {
  let text = typeof input === "string" ? input : "";
  const counts = {};
  for (const rule of RULES) {
    text = text.replace(rule.re, (...args) => {
      counts[rule.type] = (counts[rule.type] || 0) + 1;
      return rule.replace(...args);
    });
  }
  return { text, counts };
}

/**
 * Redact every string field of an object.
 * @returns {{ fields: object, summary: { applied: boolean, total: number, counts: object } }}
 */
function redactFields(fields) {
  const out = {};
  const counts = {};
  let total = 0;
  for (const [key, value] of Object.entries(fields)) {
    const r = redactText(value);
    out[key] = r.text;
    for (const [type, n] of Object.entries(r.counts)) {
      counts[type] = (counts[type] || 0) + n;
      total += n;
    }
  }
  return { fields: out, summary: { applied: total > 0, total, counts } };
}

module.exports = { redactText, redactFields, PLACEHOLDER };
