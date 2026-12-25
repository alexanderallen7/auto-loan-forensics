# Model validation report: charge-off and loss models for car loans

| | |
|---|---|
| Models | A loan scorecard, gradient boosting on the same loans, a loss forecast on the day a deal is sold, and a loss forecast for deals still running |
| Data and version | 501 deals, 29.9 million loans, filings to December 23, 2026 |
| Standard followed | [SR 26-2](https://www.federalreserve.gov/supervisionreg/srletters/sr2602.htm), Revised Guidance on Model Risk Management, April 17, 2026. It replaced SR 11-7 |
| Owner | Alex Allen. Nobody outside the project has reviewed the models |

**Conclusion.** The two loan models rank risk well inside a deal, and they did so on 253 deals sold after they were fit. The level of losses is less dependable. They expected too many charge-offs on deals sold in 2020 and too few on deals sold in 2022. The loss forecast at the sale did not pass the test the plan set for it. All four are fit for research and for explaining past deals. None is fit for approving or pricing a loan, or for buying a bond.

## 1. Purpose

SR 26-2 calls a model a complex quantitative method that applies statistical, economic or financial theory to turn data into estimates. These four qualify. The yearly returns on the site don't: they are arithmetic on payments already made.

The models answer two research questions. Could the loans that were charged off be told apart from the others on the day of the sale? And would they have forecast a deal's losses better than the lender's published number? No money, loan or price depends on them, so exposure is nil and materiality is low. A lender or investor who acted on them would raise both, and would need more than this report.

SR 26-2 is written mainly for banks with over $30 billion in assets and sets no enforceable standard. It is used here as a form to follow.

## 2. Data

Lenders file every loan in a registered deal with the SEC each month. The files of all 501 deals agree with the trusts' own monthly reports on loan counts, charge-offs and net losses, within limits fixed beforehand. The money adds up too: 0.005% of the opening balances has nothing to show for it, and 0.23% on the worst deal.

- **What is in it.** Loans that had been approved, kept for a while and picked for a public deal. Many subprime deals are sold privately and never file.
- **Inputs.** 20 facts about each loan, from a file that was public by the day of the sale. Loans added later are not scored.
- **Outcome.** A charge-off is $100 or more written off. A loan bought back counts as open until then.
- **Gaps.** Scores are missing most at Ford, Drive and Santander Drive. A missing value is its own group and is never filled in.

## 3. Method and assumptions

Each loan is followed in three-month periods from the cutoff. In each period it can be charged off, pay off or stay open. The scorecard is a logistic model on 18 of the inputs in groups, with groups that run the wrong way joined. The boosted model uses the same loans and periods and all 20 inputs. Both are refit every six months on results that were public that day. The forecast at the sale adds up each loan's chance of a charge-off times its scheduled balance, the lender's usual share of that balance still owed, and one less the lender's recent recovery rate.

| Assumption | Why | If it is wrong |
|---|---|---|
| The next three years will look like the ones before | No forecast of jobs or car prices goes in, because one made at the time would be needed | Ranking holds, the level drifts. It happened twice, as the results below show |
| Recoveries stay near the lender's last 4 deals | They differ far more between lenders than between loans | The sensitivity table below |
| A new lender behaves like the average one | It has no history | Its first deals' forecasts would be furthest off |
| Loans in a deal rise and fall together | They share a lender and a date | Intervals redraw whole deals, or lenders and quarters, and not loans |

## 4. Benchmarks

The loan models are held against the credit score alone and the lender's own interest rate alone, fit the same way. The forecast at the sale is held against (a) the lender's published loss assumption, (b) that number corrected for how the lender's last deals turned out, and (c) the average of the lender's recent deals. Forecasts for open deals are held against a development factor, the usual actuarial method.

## 5. Out-of-time results

Every deal below was sold in the six months after a refit. The models had seen none of its loans.

| Charged off within 24 months | AUC inside a deal | Log loss | Expected | Happened |
|---|---|---|---|---|
| Credit score alone | 0.691 | 0.1785 | 4.99% | 5.58% |
| Interest rate alone | 0.706 | 0.1646 | 6.20% | 5.58% |
| Scorecard | 0.798 | 0.1570 | 6.15% | 5.58% |
| Gradient boosting | 0.811 | 0.1545 | 5.79% | 5.58% |

Boosting beats the scorecard by +0.013 in AUC (+0.012 to +0.014). That passes the plan's rule and is a small gain for a model that is harder to explain. The plan treats an AUC above 0.80 as a bug until traced. The trace found every input in a file public by the sale, and an AUC of 0.499 once outcomes were shuffled. With everything that changes after a loan is made hidden, it is still 0.782.

The level was off by year. On deals sold in 2020, 5.14% of loans were expected to be charged off and 2.98% were. For 2022 it was 4.28% and 6.26%. AUC was 0.819 and 0.819.

| Average miss, net loss as a share of the pool | 24 months | 36 months |
|---|---|---|
| (a) Published number | 1.40 points | 2.42 points |
| (b) Published, corrected | 1.21 points | 1.75 points |
| (c) Lender's recent deals | 1.12 points | 1.73 points |
| (d) Loan model | 0.93 points | 1.28 points |
| (d) less (c), 95% interval | -0.45 points to +0.06 points | -1.00 points to -0.10 points |

The loan model has the smallest miss at both ages (156 and 124 deals). The plan asked for a clear win over (b) and (c) at both, and the interval against (c) at 24 months takes in zero. **So the result is reported as a null.**

For open deals, forecasts made each quarter since 2024 missed by 0.35 points a year later on average, against 0.46 points for the development factor. They ran low, by 0.27 points a year out and 0.57 points two years out. Ranges meant to hold 80% of the time held 80% and 69%.

## 6. Sensitivity

**One lender left out at a time.** The gap in AUC between boosting and the scorecard stays between 0.0122 and 0.0134. The loan model's miss less (c)'s runs from -0.21 points (without GM Financial) to -0.16 points (without AmeriCredit) at 24 months.

**The two inputs the scorecard leaves out.** With months left to pay and type of vehicle added back, its AUC rises by +0.0012, and boosting still passes the plan's rule.

**One part of the forecast changed.** Each line is the average change in forecast (d), then its average miss.

| | 24 months | 36 months |
|---|---|---|
| Charge-offs a tenth more likely in every period | 0.24 points, 1.04 points | 0.26 points, 1.39 points |
| Charge-offs a tenth less likely | -0.24 points, 0.86 points | -0.27 points, 1.21 points |
| Payoffs a fifth more likely | -0.09 points, 0.90 points | -0.14 points, 1.25 points |
| Payoffs a fifth less likely | 0.09 points, 0.97 points | 0.15 points, 1.33 points |
| Five more cents recovered per dollar charged off | -0.25 points, 0.87 points | -0.30 points, 1.22 points |
| Five fewer cents recovered | 0.25 points, 1.04 points | 0.30 points, 1.40 points |

## 7. Independent check in R

I wrote the loan endings, one lender's survival curves and the whole scorecard again in R, from the words of the [plan](plan.md) and the files as lenders sent them ([code and results](../validation)). The same project wrote both, so a mistake in the plan itself would pass.

**Where they agree.** 99.999% of 29,886,757 loans end the same way in the same month. The largest gap between the two versions of Santander Drive's curves (3,227,176 loans) is under 0.000001 points. Fit again at all 10 dates, no scorecard weight differs by more than 0.00002 in log odds, no loan's chance by more than 0.00002 points, and AUC is the same to three decimals on 253 deals. [One chart](figures/r_against_python.png) shows both versions of the curves.

**Where they differ.** 322 loans, nearly all at Ally. The file books a repossession's cost as part of the charge-off on a loan that owed a few dollars. R calls that a charge-off, Python a payoff, and the money is the same.

**What the first comparison changed.** The two versions disagreed on some loans, which led me to follow every loan's money from start to finish. Together these turned up five errors in the Python version, now fixed (plan changes 40 to 43 and 45): buyback money and payoffs that were never counted, interest CarMax's files leave out, the wrong length for some deals' first month, and loans the models stopped following a month early. R was changed three times: inputs are rounded to four bytes as Python stores them, a balance under $100 that vanishes is no longer a buyback, and a loan bought back in the first month has no time at risk.

## 8. Limits

- Nobody outside the project has challenged the work. SR 26-2 makes that kind of challenge part of sound practice.
- One stretch of history, 2017 to 2026, with [stimulus payments and a jump in car prices](https://www.federalreserve.gov/econres/notes/feds-notes/rising-auto-loan-delinquencies-and-high-monthly-payments-20240926.html) in it.
- The loans were already approved, so the models can't say who should get one. They have not been tested for fair lending.
- Lender names are an input. The models learn a lender's record and don't explain it.
- Several choices were made after some results had been seen. The [plan](plan.md) lists 15 made after the full result.

## 9. Monitoring

The limits here were set after the results were in, so passing them on past years proves little.

| What | How often | Limit | Then |
|---|---|---|---|
| AUC inside a deal, newest deals to reach 24 months | Every six months, at the refit | Below 0.75 | Trace the inputs before scoring more deals |
| Charge-offs that happened over charge-offs expected, by half-year of sale | Same | Outside 0.75 to 1.33. 4 of 10 past half-years were | Show the level with a warning, use the ranking only |
| Open deals: average miss against the development factor | Weekly, on the site | Worse for two quarters running | Go back to the development factor |
| Share of results inside the ranges | Weekly | Below 60% | Redraw the ranges |
| A new filing | Weekly | Balance off its report by over half a percent, scores missing on over half the loans, or a balance that grew | Left out, and listed with the reason |

New lenders, new kinds of loans and changes to the SEC's form call for a fresh look outside this schedule.
