# Eval results (v1, the version handed in)

29 questions: the kit's 5 examples and 24 of our own. Each score is out of 29, from three runs, because the model's code varies from run to run. Run files are in `eval/runs/` (each records its bot version).

## Scores

| | Run 1 | Run 2 | Run 3 |
|---|---|---|---|
| Baseline, with the kit's checks | 26 | 26 | 26 |
| Baseline, with the bot's refusal wording added to the checks | 28 | 28 | 27 |
| After the fix | 28 | 28 | 27 |

**The eval's own misses.** The kit counts a refusal only if it contains a phrase such as "can't" or "don't have". v1 declined two questions correctly in its own words ("Beam's data has no ad spend or marketing data."), so `DECLINE_PHRASES` in `checks.py` now includes the bot's wording, as the kit suggests. The middle row rescores the same saved answers, with no new bot calls.

**The miss in every run after the fix** is the eval's too: asked for the 2025 trial conversion rate, v1 now replies "Trials data starts in August 2026.", which is correct but isn't on the refusal list.

**One unstable question:** in run 3 after the fix, v1 asked which detail it should give about one named user's purchases, instead of refusing to look up a person. It refused in the other runs.

## What failed, and the fix

**Q: What are the monthly churn rates for 2026? → A: 100.00% every month.**

- **Why it failed:** the model's SQL kept only the subscriptions that ended in 2026 and grouped them by the month they ended. So each month's churned count and active count were the same rows.
- **The fix:** v1's prompt now says to lay out the months first and count every paid subscription against each month: the ones active at any point that month (the bottom) and the ones that ended in it (the top). An output check catches a rate of 100% in every row and retries once. Months after the data ends (2026-09-24) are left out.
- **After the fix:** January 2.00% (152 of 7,607) through August 4.49% (376 of 8,377), matching `ground_truth.sql`.

The same round also added a data-start reply for periods before a table begins, "None found" for empty results, and a line under each rate saying what its top and bottom counted. A fresh review of those changes led to six more fixes before the last runs.
