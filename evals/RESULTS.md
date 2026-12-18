# Evaluation results

**TO FILL AFTER RUN.** No evaluation has been run yet, so there are no numbers here.

To produce real results (this makes real BharatCode model calls and uses your quota):

```bash
# terminal 1: start the app with your key in .env
npx vercel dev

# terminal 2: run all 12 cases, 3 runs each (about 8 to 12 minutes)
npm run evals
```

This file is then replaced automatically with a results table. The raw diagnoses are saved in `evals/results.json`.
