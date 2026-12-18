/**
 * Verify a corrected tool call against a JSON Schema the user pasted.
 *
 * This is a small subset validator with no dependencies. Supported keywords:
 *   type, enum, const, required, properties, additionalProperties (false or schema), items,
 *   minItems, maxItems, minLength, maxLength, pattern, minimum, maximum, anyOf, oneOf
 * Any other keyword (for example $ref, allOf, format) is NOT checked and is reported in `ignoredKeywords`,
 * so a "pass" never claims more than what was actually verified.
 */

const { stripTrailingCommas } = require("./validate");

const CHECKED = new Set([
  "type", "enum", "const", "required", "properties", "additionalProperties", "items",
  "minItems", "maxItems", "minLength", "maxLength", "pattern", "minimum", "maximum", "anyOf", "oneOf",
]);
// Pure annotations: ignoring them cannot change pass/fail, so they are not reported.
const ANNOTATIONS = new Set(["$schema", "$id", "title", "description", "default", "examples", "name", "strict"]);

function typeOf(v) {
  if (v === null) return "null";
  if (Array.isArray(v)) return "array";
  return typeof v;
}

function matchesType(v, t) {
  if (t === "integer") return typeof v === "number" && Number.isInteger(v);
  if (t === "number") return typeof v === "number" && Number.isFinite(v);
  return typeOf(v) === t;
}

function validate(value, schema, path, errors, ignored) {
  if (schema === true || schema === undefined) return;
  if (schema === false) {
    errors.push(`${path}: no value is allowed here`);
    return;
  }
  if (!schema || typeof schema !== "object" || Array.isArray(schema)) return;

  for (const k of Object.keys(schema)) {
    if (!CHECKED.has(k) && !ANNOTATIONS.has(k)) ignored.add(k);
  }

  if (schema.type !== undefined) {
    const types = Array.isArray(schema.type) ? schema.type : [schema.type];
    if (!types.some((t) => matchesType(value, t))) {
      errors.push(`${path}: expected ${types.join(" or ")}, got ${typeOf(value)}`);
      return; // deeper checks would only add noise
    }
  }
  if (schema.enum !== undefined && !schema.enum.some((e) => JSON.stringify(e) === JSON.stringify(value))) {
    errors.push(`${path}: must be one of ${JSON.stringify(schema.enum)}`);
  }
  if (schema.const !== undefined && JSON.stringify(schema.const) !== JSON.stringify(value)) {
    errors.push(`${path}: must equal ${JSON.stringify(schema.const)}`);
  }

  if (typeof value === "string") {
    if (schema.minLength !== undefined && value.length < schema.minLength) errors.push(`${path}: shorter than ${schema.minLength} characters`);
    if (schema.maxLength !== undefined && value.length > schema.maxLength) errors.push(`${path}: longer than ${schema.maxLength} characters`);
    if (typeof schema.pattern === "string") {
      let re = null;
      try { re = new RegExp(schema.pattern); } catch (_) { ignored.add("pattern"); }
      if (re && !re.test(value)) errors.push(`${path}: "${value}" does not match pattern ${schema.pattern}`);
    }
  }
  if (typeof value === "number") {
    if (schema.minimum !== undefined && value < schema.minimum) errors.push(`${path}: ${value} is less than ${schema.minimum}`);
    if (schema.maximum !== undefined && value > schema.maximum) errors.push(`${path}: ${value} is greater than ${schema.maximum}`);
  }

  if (Array.isArray(value)) {
    if (schema.minItems !== undefined && value.length < schema.minItems) errors.push(`${path}: fewer than ${schema.minItems} items`);
    if (schema.maxItems !== undefined && value.length > schema.maxItems) errors.push(`${path}: more than ${schema.maxItems} items`);
    if (schema.items && typeof schema.items === "object" && !Array.isArray(schema.items)) {
      value.forEach((item, i) => validate(item, schema.items, `${path}[${i}]`, errors, ignored));
    }
  }

  if (value && typeof value === "object" && !Array.isArray(value)) {
    for (const key of schema.required || []) {
      if (!(key in value)) errors.push(`${path}: missing required property "${key}"`);
    }
    const props = schema.properties || {};
    for (const [key, sub] of Object.entries(props)) {
      if (key in value) validate(value[key], sub, `${path}.${key}`, errors, ignored);
    }
    if (schema.additionalProperties !== undefined && schema.additionalProperties !== true) {
      for (const key of Object.keys(value)) {
        if (key in props) continue;
        if (schema.additionalProperties === false) errors.push(`${path}: unexpected property "${key}"`);
        else validate(value[key], schema.additionalProperties, `${path}.${key}`, errors, ignored);
      }
    }
  }

  if (Array.isArray(schema.anyOf)) {
    const ok = schema.anyOf.some((s) => { const e = []; validate(value, s, path, e, new Set()); return e.length === 0; });
    if (!ok) errors.push(`${path}: does not match any allowed shape (anyOf)`);
  }
  if (Array.isArray(schema.oneOf)) {
    const n = schema.oneOf.filter((s) => { const e = []; validate(value, s, path, e, new Set()); return e.length === 0; }).length;
    if (n !== 1) errors.push(`${path}: must match exactly one allowed shape (oneOf), matched ${n}`);
  }
}

/** Accept a plain JSON Schema, or a whole tool definition that wraps one (OpenAI / Anthropic style). */
function unwrapSchema(s) {
  if (!s || typeof s !== "object") return s;
  if (s.function && s.function.parameters) return s.function.parameters;
  if (s.parameters && typeof s.parameters === "object") return s.parameters;
  if (s.input_schema && typeof s.input_schema === "object") return s.input_schema;
  return s;
}

/** Which part of the corrected call does the schema describe? The arguments, if there are any. */
function pickArguments(call) {
  if (!call || typeof call !== "object" || Array.isArray(call)) return { value: call, where: "whole call" };
  for (const key of ["arguments", "args", "parameters", "input"]) {
    if (call[key] !== undefined) {
      let v = call[key];
      if (typeof v === "string") {
        try { v = JSON.parse(v); } catch (_) { /* validate the raw string and let type checks fail */ }
      }
      return { value: v, where: key };
    }
  }
  return { value: call, where: "whole call" };
}

/**
 * @param schemaText  string pasted by the user (JSON Schema for the tool's arguments)
 * @param correctedToolCall  object | array | string | null (from the model)
 * @returns {{ status: "skipped"|"schema_invalid"|"no_tool_call"|"pass"|"fail", errors: string[], ignoredKeywords: string[], checked?: string }}
 */
function verifyToolCall(schemaText, correctedToolCall) {
  const base = { errors: [], ignoredKeywords: [] };
  if (typeof schemaText !== "string" || !schemaText.trim()) return { status: "skipped", ...base };

  let schema;
  try {
    schema = JSON.parse(schemaText);
  } catch (_) {
    try {
      schema = JSON.parse(stripTrailingCommas(schemaText));
    } catch (e) {
      return { status: "schema_invalid", ...base, errors: ["The pasted tool schema is not valid JSON."] };
    }
  }
  schema = unwrapSchema(schema);
  if (typeof schema !== "boolean" && (!schema || typeof schema !== "object" || Array.isArray(schema))) {
    return { status: "schema_invalid", ...base, errors: ["The pasted tool schema must be a JSON object."] };
  }

  let call = correctedToolCall;
  if (typeof call === "string") {
    try { call = JSON.parse(call); } catch (_) { call = undefined; }
  }
  if (call === null || call === undefined || typeof call !== "object") {
    return { status: "no_tool_call", ...base };
  }

  const { value, where } = pickArguments(call);
  const errors = [];
  const ignored = new Set();
  validate(value, schema, "$", errors, ignored);
  return {
    status: errors.length ? "fail" : "pass",
    errors,
    ignoredKeywords: [...ignored].sort(),
    checked: where,
  };
}

module.exports = { verifyToolCall, validate, unwrapSchema, pickArguments };
