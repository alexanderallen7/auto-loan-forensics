# The check in R

Three parts of the project written a second time, in R, without calling any of the Python code. The
[validation report](../docs/model_validation.md) says where the two versions agree, where they differ, and
what each one had wrong.

| File | What it does |
|---|---|
| `endings.R` | How and when each loan ended, from its monthly records as the lender filed them |
| `survival.R` | The same for every loan of a lender, and the share charged off and paid off by each month, with the `survival` package |
| `hazard.R` | Puts the inputs into groups, joins groups that run the wrong way, and fits the scorecard |
| `scorecard.R` | Fits it at each refit date and scores the deals sold in the six months after |
| `columns.R` | Reads the columns Python writes out for R |

`python -m alf rcheck` hands R the records, runs these files and compares the answers with Python's. It needs R
with its standard packages. The rules in `endings.R` were written from the words of the [plan](../docs/plan.md)
and not from the Python code. The scorecard is fit on the same loans in both, so what it checks is the fit and
the scoring.

What is kept, in `results/`:

| Table | What is in it |
|---|---|
| `endings.csv` | For each lender, how many loans the two versions follow to a different end |
| `curves.csv` | Santander Drive's curves by credit score, from both |
| `weights.csv` | Every scorecard weight at every refit, from both |
| `scores.csv` | AUC and expected charge-offs on every deal scored, from both |

No table describes a group of fewer than 30 loans.
