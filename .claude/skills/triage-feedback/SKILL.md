---
name: triage-feedback
description: Work through answers people flagged as wrong and turn each into a lasting fix. Use when asked to review feedback, or when the review queue (Behind the numbers, Flagged answers) has open items.
---

# Triage feedback

Flagged answers are in `sites/learning/feedback.json` (question, answer, the person's note, the full trail of steps).

For each open item:
1. **Reproduce it.** Ask the same question with the same inputs: `.venv/bin/python -m flexconnect.analyst "<question>"`.
2. **Find which kind of mistake it was:**
   - a one-off lookup asked the wrong thing (for example it read every wait year): add or fix a **named metric** in
     `flexconnect/metrics.yml` so the question no longer needs free SQL;
   - a number was right but paired or described wrongly: have the **tool** return it ready-made (a range, a share);
   - the data was wrong: fix it at the source and add a check in `flexconnect/checks.py`;
   - the rulebook allowed it: tighten one line of `SYSTEM` in `flexconnect/analyst.py`.
3. **Write the test first.** Add it with `feedback.to_test(...)` or in the app: what a right answer must contain and
   must not contain. Shipped lessons go in `data/learned_tests.json`.
4. **Fix, then run** `EVALS=agent .venv/bin/python evals.py`. The new test must pass and no old one may break.
5. If a flagged answer used a good one-off lookup that was simply unverified, keep it with
   `feedback.verify_lookup(...)`, or better, promote it to a named metric.
