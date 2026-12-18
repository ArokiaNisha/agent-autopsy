# Evaluation results

**TO FILL AFTER RUN.** No evaluation has been run yet, so there are no numbers here.

To produce real results (this makes real model calls and uses your quota):

```bash
# terminal 1: start the app with your key in .env
uvicorn api.debug:app --env-file .env --port 3000

# terminal 2: run all 12 cases, 3 runs each (about 10 minutes)
python scripts/run_evals.py --url http://localhost:3000/api/debug
```

This file is then replaced automatically with a results table. The raw diagnoses are saved in `evals/results.json`.
