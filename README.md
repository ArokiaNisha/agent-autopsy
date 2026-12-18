# Agent Autopsy

> **Find why your AI agent failed. Fix the prompt, tool call, or workflow.**

[![CI](https://github.com/ArokiaNisha/agent-autopsy/actions/workflows/ci.yml/badge.svg)](https://github.com/ArokiaNisha/agent-autopsy/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-3b82f6)](LICENSE)
![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-3776ab) ![FastAPI](https://img.shields.io/badge/FastAPI-Pydantic-009688)

**Live demo:** https://agent-autopsy-gamma.vercel.app

Paste a failed agent run (prompt, tool call, tool output, error). Agent Autopsy finds the earliest likely failure and returns a structured diagnosis, a rewritten prompt and a corrected tool call.
The backend is Python (FastAPI + Pydantic) on a Vercel function. It masks secrets and personal data before calling the model, validates the model's JSON, and can check the fix against your tool schema.
The LLM provider is configurable: OpenAI (Chat Completions shape) or Anthropic (Messages API), chosen with `LLM_PROVIDER`. No login, no database.

## What you get

| Field | Meaning |
|---|---|
| `issue` | Short title |
| `failure_type` | `prompt`, `tool_call`, `json_format`, `missing_context`, `model_output` or `workflow` |
| `root_cause` | Why it failed |
| `problematic_step` | The exact field or step that failed first |
| `confidence` | `high`, `medium` or `low` (reported by the model) |
| `improved_prompt` | A complete rewritten prompt |
| `corrected_tool_call` | Valid JSON you can copy, or `null` |
| `next_steps` | Ordered actions, including how to verify the fix |

The UI also has a Before / After view, copy buttons, saved cases (browser localStorage) and Markdown download.

**Verify fix (optional):** paste the tool's JSON Schema, or the whole tool definition, into the *Tool schema* field. The backend then checks the corrected call's arguments with the `jsonschema` library and shows PASS or FAIL with the exact errors. Remote `$ref` lookups are disabled, and `format` is not enforced (the UI says so).

## Example: before and after

From eval case 1 (`evals/cases.json`). A support agent looks up an order that exists, but the lookup fails.

**Before** (tool call that failed with `ORDER_NOT_FOUND`):

```json
{"tool": "get_order_status", "arguments": {"order_id": " ORD-10482 "}}
```

**After** (the fix this case expects):

```json
{"tool": "get_order_status", "arguments": {"order_id": "ORD-10482"}}
```

Expected diagnosis: `failure_type: tool_call`, root cause is the leading and trailing spaces in `order_id`, and the prompt should tell the agent to trim IDs. This is the hand-written expectation used for scoring, not a recorded model answer. The real output is worded differently each time.

## Screenshots

Screenshots are not added yet. They need a real model run; the steps are in [docs/screenshots/README.md](docs/screenshots/README.md). After adding them, remove the comment markers around the table:

<!--
| Diagnosis | Before / After |
|---|---|
| ![Diagnosis](docs/screenshots/diagnosis.png) | ![Before and after](docs/screenshots/before-after.png) |
-->

## How it works

```text
Browser (static page: index.html, app.js)
   |  POST /api/debug  (JSON)
   v
FastAPI app on a Vercel Python function (api/debug.py)
   1. Pydantic validates the request: size limits, required fields
   2. per-IP rate limit
   3. redact secrets / emails / phones              autopsy/redact.py
   4. call the configured LLM (OpenAI or Anthropic)  autopsy/providers.py  (key from env var only)
   5. extract + normalize the JSON answer           autopsy/validate.py
      one retry if the answer is not usable JSON
   6. check the corrected call against your schema  autopsy/schema_check.py
   v
Diagnosis + warnings + redaction summary + schema check -> browser
```

## Evaluation

12 realistic failed runs live in [`evals/cases.json`](evals/cases.json) (human-readable version: [`EVAL_CASES.md`](EVAL_CASES.md)), two for each failure type. `scripts/run_evals.py` sends each case to `/api/debug` three times and records:

- expected vs actual `failure_type`
- whether the root cause mentions a key idea (simple keyword check, not proof of correctness)
- whether the corrected tool call is valid JSON
- whether the three runs agree

<!-- EVAL_TABLE_START -->
| Metric | Result |
|---|---|
| Failure-type accuracy | **TO FILL AFTER RUN** |
| Correct in all 3 runs | **TO FILL AFTER RUN** |
| Same failure type in all 3 runs | **TO FILL AFTER RUN** |

No evaluation has been run yet, so there are no published numbers. Run the command below; it fills this table and writes [evals/RESULTS.md](evals/RESULTS.md).
<!-- EVAL_TABLE_END -->

```bash
python scripts/run_evals.py --url https://agent-autopsy-gamma.vercel.app/api/debug
```

This makes 36 real model calls (about 10 minutes) and uses your LLM provider quota. The script needs no API key; the key stays on the server.

## Design decisions

- **Guided form, not one text box.** Each field (system prompt, tool call, tool output, error, expected output) is a different kind of evidence. Separate fields stop people leaving out the part that explains the bug.
- **Earliest failure first.** A tool error is usually a symptom of a bad tool call or prompt before it. The system prompt tells the model to blame the earliest cause, not the last error.
- **Fixed JSON schema, enforced in code.** The UI, the copy buttons and the evals all depend on the same fields. Pydantic models define the request and the diagnosis. The extraction step repairs small problems (code fences, trailing commas, wrong casing), falls back to safe values with a visible warning, and retries once on unusable output.
- **Redact before sending.** People paste real logs. Masking obvious secrets and personal data on the server, before the model call, is a cheap safety net. It is not a guarantee (see limitations).
- **Real JSON Schema for the verify step.** It uses the `jsonschema` library instead of a hand-written checker, with remote `$ref` fetching turned off so a pasted schema can never make the server call a URL.

## Known limitations

- **No published accuracy yet.** Until the evals are run, treat every diagnosis as a hypothesis. The model can be wrong, and `confidence` is not a measured probability.
- **The 12 eval cases were written by the project author.** They are a small smoke test, not a benchmark. The root-cause keyword check is rough.
- **Redaction is regex-based and best effort.** It misses secrets with no recognizable pattern, and it can mask harmless text (any email address, or a 10-digit ID starting with 6 to 9 that looks like a mobile number). The model sees `[REDACTED_...]` placeholders, which can slightly change a diagnosis.
- **Agent Autopsy only sees what you paste.** It cannot re-run your agent. The schema check only proves the corrected call matches the schema you pasted, not that the fix works.
- **No authentication.** CORS limits browsers, not other clients. Anyone who finds the backend URL can spend your LLM provider quota. The per-IP rate limit is in memory and resets on cold starts.
- **Your text goes to the LLM provider** (OpenAI or Anthropic, whichever you configure), after redaction. Check that provider's privacy terms before pasting anything sensitive.
- **Needs a funded provider account.** With no credit or an invalid key the provider returns 401, 402 or 429 and the app shows a clear error.

## Run locally

Needs Python 3.12 or newer and an OpenAI or Anthropic API key.

```bash
git clone https://github.com/ArokiaNisha/agent-autopsy.git
cd agent-autopsy
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
cp .env.example .env               # Windows: copy .env.example .env
# edit .env: set LLM_PROVIDER and the matching key (see Configuration)
uvicorn api.debug:app --env-file .env --port 3000
```

Open http://localhost:3000. With `SERVE_STATIC=1` (set in `.env.example`) the same server also serves the web page.

## Configuration

All keys stay in backend environment variables (a local `.env`, or Vercel project settings). Never commit `.env`.

| Variable | Needed when | Meaning |
|---|---|---|
| `LLM_PROVIDER` | optional | `openai` (default) or `anthropic` |
| `OPENAI_API_KEY` | provider `openai` | your OpenAI key |
| `OPENAI_MODEL` | provider `openai` | a model name your account can use (no default is assumed) |
| `OPENAI_BASE_URL` | optional | any OpenAI-compatible endpoint (default `https://api.openai.com/v1`) |
| `ANTHROPIC_API_KEY` | provider `anthropic` | your Anthropic key |
| `ANTHROPIC_MODEL` | optional | default `claude-haiku-5-5` |
| `LLM_MAX_TOKENS` | optional | default 8000 |
| `LLM_TEMPERATURE` | optional | not sent unless set (reasoning models reject it) |
| `RATE_LIMIT_PER_MIN` | optional | requests per IP per minute, default 10 |
| `UPSTASH_REDIS_REST_URL`, `UPSTASH_REDIS_REST_TOKEN` | optional | shared rate-limit counters (also accepts Vercel's `KV_REST_API_URL` / `KV_REST_API_TOKEN`) |
| `DAILY_REQUEST_CAP` | optional | max requests per UTC day across all callers; needs Upstash |

### Protecting your LLM quota

The API has no login, so anyone with the URL can call it. Without Redis the per-IP limit lives in memory and resets on every cold start, so treat it as best effort. For a public deployment, add a free [Upstash Redis](https://upstash.com) database (Vercel Marketplace, or set the two `UPSTASH_*` variables) and set `DAILY_REQUEST_CAP`. Counters are then shared by all instances, and the daily cap bounds your worst-case spend. If Redis is unreachable the API falls back to the in-memory limit instead of failing. Also set a monthly spend limit in your LLM provider dashboard.

OpenAI requests use `max_completion_tokens`, not the deprecated `max_tokens`.

## Tests

```bash
pytest
```

No network and no API key needed. The tests cover redaction (including false positives), JSON extraction and normalization, the schema check, the API (validation, retry, error mapping, CORS, rate limit), the eval scoring, and a check that README links point to files that exist.

## Deploy

1. **Vercel:** import the repo, framework preset *Other*. Vercel installs `requirements.txt` and runs `api/debug.py` as a Python function.
2. Set `LLM_PROVIDER` and the matching variables from the Configuration table. Optionally set `ALLOWED_ORIGINS` (for example `https://your-frontend.example.com`) only if the static frontend is hosted on a different origin than the API.
3. After changing an environment variable, redeploy.

The API key lives only in Vercel environment variables. It is never in the browser or in this repository.

## Project structure

```text
agent-autopsy/
├── index.html  styles.css  app.js     # static frontend
├── api/debug.py          # FastAPI app: POST /api/debug (Vercel function)
├── autopsy/
│   ├── models.py         # Pydantic request, diagnosis and response models
│   ├── prompt.py         # system prompt and message builder
│   ├── redact.py         # secret / PII masking
│   ├── validate.py       # JSON extraction + normalization
│   ├── schema_check.py   # verify a corrected tool call against a pasted schema
│   ├── ratelimit.py      # per-IP + daily limits (Upstash Redis, in-memory fallback)
│   └── service.py        # the flow: redact, call model, retry, verify
├── evals/
│   ├── cases.json        # 12 machine-readable cases
│   ├── score.py          # scoring + report rendering
│   └── RESULTS.md        # filled in by scripts/run_evals.py
├── scripts/run_evals.py  # eval runner (real model calls)
├── tests/                # pytest suite
├── EVAL_CASES.md  examples/  docs/
├── .github/workflows/ci.yml
└── requirements.txt  requirements-dev.txt  vercel.json  pytest.ini
```

## Roadmap

- Run the evals and publish the real results
- Add the three screenshots
- Import runs from common agent log formats
- Shared case history for teams

## License

MIT © 2026 Arokia Nisha. See [LICENSE](LICENSE).

