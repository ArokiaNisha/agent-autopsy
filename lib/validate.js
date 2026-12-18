/**
 * Parse and normalize the model's JSON diagnosis.
 * Pure functions, no network: easy to unit test.
 */

const FAILURE_TYPES = ["prompt", "tool_call", "json_format", "missing_context", "model_output", "workflow"];
const CONFIDENCES = ["high", "medium", "low"];
const FALLBACK_TYPE = "workflow";
const FALLBACK_CONFIDENCE = "low";

class ModelOutputError extends Error {
  constructor(message) {
    super(message);
    this.name = "ModelOutputError";
  }
}

/** Remove commas that sit right before a } or ] (outside of strings). */
function stripTrailingCommas(text) {
  let out = "";
  let inString = false;
  let escaped = false;
  for (let i = 0; i < text.length; i++) {
    const ch = text[i];
    if (inString) {
      out += ch;
      if (escaped) escaped = false;
      else if (ch === "\\") escaped = true;
      else if (ch === '"') inString = false;
      continue;
    }
    if (ch === '"') {
      inString = true;
      out += ch;
      continue;
    }
    if (ch === ",") {
      let j = i + 1;
      while (j < text.length && /\s/.test(text[j])) j++;
      if (text[j] === "}" || text[j] === "]") continue; // drop the comma
    }
    out += ch;
  }
  return out;
}

/** Find the first balanced {...} block, ignoring braces inside strings. */
function firstJsonObject(text) {
  const start = text.indexOf("{");
  if (start === -1) return null;
  let depth = 0;
  let inString = false;
  let escaped = false;
  for (let i = start; i < text.length; i++) {
    const ch = text[i];
    if (inString) {
      if (escaped) escaped = false;
      else if (ch === "\\") escaped = true;
      else if (ch === '"') inString = false;
      continue;
    }
    if (ch === '"') inString = true;
    else if (ch === "{") depth++;
    else if (ch === "}") {
      depth--;
      if (depth === 0) return text.slice(start, i + 1);
    }
  }
  return null;
}

/**
 * Turn raw model text into a JS object.
 * Handles: markdown fences, text before/after the JSON, trailing commas.
 * Throws ModelOutputError when no JSON object can be recovered.
 */
function parseModelJson(text) {
  if (typeof text !== "string" || !text.trim()) {
    throw new ModelOutputError("The model returned an empty answer.");
  }
  let t = text.trim().replace(/^```(?:json)?\s*/i, "").replace(/\s*```\s*$/, "");

  const candidates = [t];
  const block = firstJsonObject(t);
  if (block && block !== t) candidates.push(block);

  for (const c of candidates) {
    for (const attempt of [c, stripTrailingCommas(c)]) {
      try {
        const v = JSON.parse(attempt);
        if (v && typeof v === "object" && !Array.isArray(v)) return v;
      } catch (_) {
        /* try next */
      }
    }
  }
  throw new ModelOutputError("The model did not return a valid JSON object.");
}

const asString = (v) => (typeof v === "string" && v.trim() ? v.trim() : "");

/**
 * Validate and normalize a parsed object into the fixed schema.
 * Returns { diagnosis, warnings }. Throws ModelOutputError if there is nothing usable.
 */
function normalizeDiagnosis(raw) {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) {
    throw new ModelOutputError("The model JSON is not an object.");
  }
  const warnings = [];

  const issue = asString(raw.issue);
  const rootCause = asString(raw.root_cause);
  if (!issue && !rootCause) {
    throw new ModelOutputError("The model JSON has neither 'issue' nor 'root_cause'.");
  }

  let failureType = asString(raw.failure_type).toLowerCase();
  if (!FAILURE_TYPES.includes(failureType)) {
    warnings.push(
      failureType
        ? `Unknown failure_type "${failureType}", defaulted to "${FALLBACK_TYPE}".`
        : `Missing failure_type, defaulted to "${FALLBACK_TYPE}".`
    );
    failureType = FALLBACK_TYPE;
  }

  let confidence = asString(raw.confidence).toLowerCase();
  if (!CONFIDENCES.includes(confidence)) {
    warnings.push(`Invalid or missing confidence, defaulted to "${FALLBACK_CONFIDENCE}".`);
    confidence = FALLBACK_CONFIDENCE;
  }

  // corrected_tool_call: object/array stays; a JSON string is parsed; "null"/empty -> null
  let corrected = raw.corrected_tool_call;
  if (typeof corrected === "string") {
    const s = corrected.trim().replace(/^```(?:json)?\s*/i, "").replace(/\s*```$/, "");
    if (!s || s.toLowerCase() === "null") corrected = null;
    else {
      try {
        corrected = JSON.parse(s);
      } catch (_) {
        try {
          corrected = JSON.parse(stripTrailingCommas(s));
        } catch (_2) {
          warnings.push("corrected_tool_call is not valid JSON; shown as plain text.");
          corrected = s;
        }
      }
    }
  }
  if (corrected === undefined) corrected = null;

  let steps = Array.isArray(raw.next_steps) ? raw.next_steps : typeof raw.next_steps === "string" ? [raw.next_steps] : [];
  steps = steps.map((s) => String(s).trim()).filter(Boolean).slice(0, 8);
  if (steps.length === 0) {
    warnings.push("The model gave no next_steps.");
    steps = ["Re-run the agent with the improved prompt and compare the result."];
  }

  const improvedPrompt = asString(raw.improved_prompt);
  if (!improvedPrompt) warnings.push("The model gave no improved_prompt.");
  const problematicStep = asString(raw.problematic_step);
  if (!problematicStep) warnings.push("The model did not name a problematic_step.");
  if (!rootCause) warnings.push("The model gave no root_cause.");
  if (!issue) warnings.push("The model gave no issue title.");

  return {
    diagnosis: {
      issue: issue || "Agent failure",
      failure_type: failureType,
      root_cause: rootCause || "The model did not provide a root cause.",
      problematic_step: problematicStep || "Not identified",
      confidence,
      improved_prompt: improvedPrompt,
      corrected_tool_call: corrected,
      next_steps: steps,
    },
    warnings,
  };
}

/** parse + normalize in one call. */
function parseDiagnosis(text) {
  return normalizeDiagnosis(parseModelJson(text));
}

module.exports = {
  FAILURE_TYPES,
  CONFIDENCES,
  ModelOutputError,
  stripTrailingCommas,
  parseModelJson,
  normalizeDiagnosis,
  parseDiagnosis,
};
