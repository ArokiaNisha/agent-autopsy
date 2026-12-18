# Agent Autopsy

> **Find why your AI agent failed. Fix the prompt, tool call, or workflow.**

[![CI](https://github.com/ArokiaNisha/agent-autopsy/actions/workflows/ci.yml/badge.svg)](https://github.com/ArokiaNisha/agent-autopsy/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-3b82f6)](LICENSE)
[![Powered by BharatCode](https://img.shields.io/badge/Powered%20by-BharatCode-22d3ee)](https://bharatcode.ai)

**Live demo:** https://agent-autopsy-gamma.vercel.app

Paste a failed agent run (prompt, tool call, tool output, error). Agent Autopsy finds the earliest likely failure and returns a structured diagnosis, a rewritten prompt and a corrected tool call.
Secrets, emails and phone numbers are masked on the server before anything reaches the model.
It runs on the BharatCode model API (`qwen-3.8-27b`) behind one small Vercel function. No login, no database.

<!-- Demo GIF: add docs/screenshots/demo.gif, then uncomment the next line
![Demo](docs/screenshots/demo.gif)
-->
*Demo GIF: not recorded yet.*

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

**Verify fix (optional):** paste the tool's JSON Schema (or the whole tool definition) in the *Tool schema* field. After the diagnosis, the backend checks the corrected tool call's arguments against it and shows PASS or FAIL with the exact errors. It supports a subset of JSON Schema (`type`, `required`, `properties`, `enum`, `pattern`, `items`, `minimum`/`maximum`, `anyOf`/`oneOf` and a few more) and lists any keywords it did not check, such as `$ref`.

## Screenshots

| Input form | Result panel | Before / After |
|---|---|---|
| ![Input form](docs/screenshots/01-input-form.png) | ![Result panel](docs/screenshots/02-result-panel.png) | ![Before and after](docs/screenshots/03-before-after.png) |

See [docs/screenshots/README.md](docs/screenshots/README.md) for what each shot should show.

## How it works

```text
Browser (form)
   |  POST /api/debug
   v
Vercel function (api/debug.js)
   1. validate input and size limits, rate limit per IP
   2. redact secrets / emails / phones         (lib/redact.js)
   3. call BharatCode chat completions         (key from env var only)
   4. parse + validate the JSON answer         (lib/validate.js)
      one retry if the answer is not usable JSON
   5. check the corrected call against the     (lib/schema-check.js)
      pasted tool schema, if any
   v
Diagnosis + redaction summary -> browser
```

## Evaluation

12 realistic failed runs live in [`evals/cases.json`](evals/cases.json) (human-readable version: [`EVAL_CASES.md`](EVAL_CASES.md)), two for each failure type. `scripts/run-evals.js` sends each case to `/api/debug` three times and records:

- expected vs actual `failure_type`
- whether the root cause mentions a key idea (simple keyword check, not proof of correctness)
- whether the corrected tool call is valid JSON
- whether the three runs agree

| Metric | Result |
|---|---|
| Failure-type accuracy | **TO FILL AFTER RUN** (X/12) |
| Correct in all 3 runs | **TO FILL AFTER RUN** (X/12) |
| Same type in all 3 runs | **TO FILL AFTER RUN** (X/12) |

No evaluation has been run yet, so there are no published numbers. Full table and misses will appear in [evals/RESULTS.md](evals/RESULTS.md) after you run:

```bash
npx vercel dev        # terminal 1 (needs your key in .env)
npm run evals         # terminal 2: 36 real model calls, about 10 minutes
```

## Design decisions

- **Guided form, not one text box.** Each field (system prompt, tool call, tool output, error, expected output) is a different kind of evidence. Separate fields stop people leaving out the part that explains the bug.
- **Earliest failure first.** A tool error is usually a symptom of a bad tool call or prompt before it. The system prompt tells the model to blame the earliest cause, not the last error.
- **Fixed JSON schema.** The UI, the copy buttons and the evals all depend on the same fields. The backend validates every answer, repairs small problems (fences, trailing commas, wrong casing), falls back to safe values with a visible warning, and retries once on unusable output.
- **Redact before sending.** People paste real logs. Masking obvious secrets and personal data on the server, before the model call, is a cheap safety net. It is not a guarantee (see limitations).

## Known limitations

- **No published accuracy yet.** Until the evals are run, treat every diagnosis as a hypothesis. The model can be wrong, and `confidence` is not a measured probability.
- **The 12 eval cases were written by the project author.** They are a small smoke test, not a benchmark. The root-cause keyword check is rough.
- **Redaction is regex-based and best effort.** It misses secrets with no recognizable pattern, and it can mask harmless text (any email address, or a 10-digit ID starting with 6 to 9 that looks like a mobile number). The model sees `[REDACTED_...]` placeholders, which can slightly change a diagnosis.
- **Agent Autopsy only sees what you paste.** It cannot re-run your agent. The optional schema check only proves the corrected call matches the schema you pasted, not that the fix works.
- **No authentication.** CORS limits browsers, not other clients. Anyone who finds the backend URL can spend your BharatCode quota. The per-IP rate limit is in memory and resets on cold starts.
- **Your text goes to BharatCode.** Check BharatCode's own privacy terms before pasting anything sensitive.
- **Needs BharatCode API access.** Without an eligible plan or verified student access the API returns 402 and the app shows that error.
- **Tests run on Node 22 in CI.** The Vercel project is set to Node 26.x. The code uses only standard Node features.

## Run locally

Needs Node.js and a BharatCode API key.

```bash
git clone https://github.com/ArokiaNisha/agent-autopsy.git
cd agent-autopsy
cp .env.example .env      # Windows: copy .env.example .env
# edit .env and set BHARATCODE_API_KEY
npx vercel dev            # open http://localhost:3000
```

Run the unit tests (no network, no API key needed):

```bash
npm test
```

## Deploy

1. **Backend + site on Vercel:** import the repo, framework preset *Other*, and set `BHARATCODE_API_KEY`, `BHARATCODE_MODEL=qwen-3.8-27b` and `ALLOWED_ORIGINS` (your GitHub Pages origin, if you use it).
2. **Optional GitHub Pages frontend:** Settings, Pages, deploy from `main` and `/ (root)`. Set `BACKEND_URL` in `app.js` to your Vercel URL.
3. After changing an environment variable, redeploy in Vercel.

The API key lives only in Vercel environment variables. It is never in the browser or in this repository.

## Project structure

```text
agent-autopsy/
├── BharatCode.txt        # required by the BharatCode Build League, keep in the repo root
├── README.md
├── EVAL_CASES.md         # human-readable eval cases
├── LICENSE
├── index.html  styles.css  app.js     # frontend
├── api/debug.js          # POST /api/debug (Vercel function)
├── lib/
│   ├── redact.js         # secret / PII masking
│   ├── validate.js       # parse + normalize the model's JSON
│   └── schema-check.js   # verify a corrected tool call against a pasted schema
├── evals/
│   ├── cases.json        # 12 machine-readable cases
│   ├── score.js          # scoring + report rendering
│   └── RESULTS.md        # filled in by npm run evals
├── scripts/run-evals.js  # eval runner (real model calls)
├── tests/                # node:test unit tests
├── .github/workflows/ci.yml
├── examples/  docs/
└── package.json  vercel.json  .env.example
```

## Roadmap

- Run the evals and publish the real results
- Full JSON Schema support in the verify step (`$ref`, `allOf`, `format`)
- Import runs from common agent log formats
- Shared case history for teams

## License

MIT © 2026 Arokia Nisha. See [LICENSE](LICENSE).

Built for the BharatCode Build League. Powered by BharatCode.
