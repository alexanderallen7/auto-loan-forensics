# Model validation report: charge-off and loss models for car loans

| | |
|---|---|
| Models | A loan scorecard, gradient boosting on the same loans, a loss forecast on the day a deal is sold, and a loss forecast for deals still running |
| Data and version | 501 deals, 29.9 million loans, filings to December 23, 2026. Model code at commit 1aec9cd |
| Standard followed | [SR 26-2](https://www.federalreserve.gov/supervisionreg/srletters/sr2602.htm), Revised Guidance on Model Risk Management, April 17, 2026. It replaced SR 11-7 |
| Owner | Alex Allen. Nobody outside the project has reviewed the models |

**Conclusion.** The two loan models rank risk well inside a deal, on 253 deals sold after they were fit, and less well in subprime deals, where most charge-offs are. The level of losses is less dependable. They expected too many charge-offs on 2020 deals and too few on 2022 deals. The loss forecast at the sale did not pass the test the plan set for it. All four are fit for research and for explaining past deals. None is fit for approving or pricing a loan, or for buying a bond.

## 1. Purpose

SR 26-2 calls a model a complex quantitative method that applies statistical, economic or financial theory to turn data into estimates. These four qualify. The yearly returns on the site don't: they are arithmetic on payments already made.

The models answer two research questions. Could the loans that were charged off be told apart from the others on the day of the sale? And would they have forecast a deal's losses better than the lender's published number? No money or loan depends on them, so materiality is low. SR 26-2 is written mainly for banks with over $30 billion in assets and is used here as a form to follow.

## 2. Data

Lenders file every loan in a registered deal with the SEC each month. The files of all 501 deals agree with the trusts' own monthly reports on loan counts, charge-offs and net losses, within limits fixed beforehand. Interest is within 0.3% of the reports and principal within 0.17%.

- **What is in it.** Loans that had been approved, kept for a while and picked for a public deal. Many subprime deals are sold privately and never file.
- **Inputs.** 20 facts from a file that was public by the day of the sale: rate, amount, length, months since it was made, months left, share still owed, payment against income, loan against car value, the car's value, age, type and whether it was used, credit score, co-borrower, income and job checks, state, days late, subsidy, and lender. Loans added later are not scored.
- **Outcome.** A charge-off is $100 or more written off. 44,638 loans bought back before month 24 are left out of that test, 26,827 of them already 60 or more days late. Nobody can say how they would have ended.
- **Gaps.** Scores are missing most at Ford, Drive and Santander Drive. A missing value is its own group and is never filled in.

## 3. Method and assumptions

Each loan is followed in three-month periods from the cutoff. In each it can be charged off, pay off or stay open. The scorecard is a logistic model on 18 of the inputs in groups. Risk has to rise with the rate, the length, the payment, the loan against the car's value, days late, the car's age and a used car, and fall with the score and a co-borrower. Groups that run the wrong way are joined. The boosted model uses the same loans and all 20 inputs. Both are refit every six months on results that were public that day. The forecast at the sale adds up each loan's chance of a charge-off times its scheduled balance, the lender's usual share of that balance still owed, and one less the lender's recent recovery rate.

| Assumption | Why | If it is wrong |
|---|---|---|
| The next three years will look like the ones before | Doing better takes a forecast of jobs and car prices | Ranking holds, the level drifts. It happened twice, as shown below |
| Recoveries stay near the lender's last 4 deals | They differ more between lenders than between loans | The loss forecast moves, as shown below |
| A new lender behaves like the average one | It has no history | The level would be off. So far it was close, as shown below |
| Loans in a deal rise and fall together | They share a lender and a date | Intervals redraw whole deals, or lenders and quarters |

## 4. Benchmarks

The loan models are held against the credit score alone and the lender's own rate alone, fit the same way. The forecast at the sale is held against (a) the lender's published loss assumption, (b) that number corrected for how the lender's last deals turned out, and (c) the average of the lender's recent deals. Forecasts for open deals are held against a development factor, the usual actuarial method.

## 5. Out-of-time results

Every deal below was sold in the six months after a refit, and the models had seen none of its loans.

| Charged off within 24 months | AUC inside a deal | Subprime | Prime | Log loss | Expected | Happened |
|---|---|---|---|---|---|---|
| Credit score alone | 0.691 | 0.551 | 0.752 | 0.1787 | 5.00% | 5.59% |
| Interest rate alone | 0.706 | 0.658 | 0.727 | 0.1648 | 6.20% | 5.59% |
| Scorecard | 0.798 | 0.695 | 0.843 | 0.1571 | 6.15% | 5.59% |
| Gradient boosting | 0.811 | 0.705 | 0.858 | 0.1546 | 5.80% | 5.59% |

Boosting beats the scorecard by +0.013 in AUC (+0.012 to +0.014). That passes the plan's rule and is a small gain for a model that is harder to explain. Subprime deals hold 82% of the charge-offs, so for a bad loan picked at random boosting's AUC is 0.732.

**Look-ahead.** The plan treats an AUC above 0.80 as a bug until traced. An early version did read some balances and days late from files filed after the sale. Now everything filed later is replaced with random numbers, the inputs are built again, and they must not change. They don't, in all 253 test deals. With everything that moves after a loan is made hidden, AUC is still 0.784.

**Fit.** On loans they learned from, boosting has an AUC of 0.838 and the scorecard 0.809. Boosting expected 30.5% of the riskiest tenth of loans to be charged off, and 28.3% were. In the safest half the two are never more than about a tenth of a point apart.

**The level.** On deals sold in 2020, 5.16% of loans were expected to be charged off and 2.98% were. For 2022 it was 4.32% and 6.26%. AUC held, at 0.820 and 0.819.

**Drift and new lenders.** Between training and test, none of the scorecard's 17 inputs besides the lender averages a population stability index over 0.25, the usual mark of a large shift. The interest rate (0.32) and the income check (0.39) passed it at one refit each. 10 test deals came from lenders the models had never seen. There, 15.10% of loans were expected to be charged off and 16.68% were.

| Average miss, net loss as a share of the pool | 24 months | 36 months | 36 months, every deal |
|---|---|---|---|
| (a) Published number | 1.39 points | 2.42 points |  |
| (b) Published, corrected | 1.21 points | 1.75 points |  |
| (c) Lender's recent deals | 1.12 points | 1.73 points | 1.75 points |
| (d) Loan model | 0.93 points | 1.28 points | 1.53 points |
| (d) less (c), 95% interval | -0.46 points to +0.07 points | -1.01 points to -0.10 points | -0.72 points to +0.35 points |

The loan model has the smallest miss at both ages (156 and 124 deals). The plan asked for a clear win over (b) and (c) at both, and the interval against (c) at 24 months takes in zero. **So the result is reported as a null.** The last column adds deals whose lender publishes no number, 184 in all. The model does worst there on Exeter's 12, too low by 9.40 points on average.

For open deals, forecasts made every January and July since 2024 missed by 0.35 points a year later on average, against 0.46 points for the development factor. They ran low, by 0.27 points a year out and 0.57 points two years out. Ranges meant to hold 80% of the time held 80% and 69%.

## 6. Sensitivity

**One lender left out at a time.** The gap in AUC between boosting and the scorecard stays between 0.0122 and 0.0134. The loan model's miss less (c)'s runs from -0.21 points (without GM Financial) to -0.16 points (without AmeriCredit) at 24 months.

**The two inputs the scorecard leaves out.** With months left and type of vehicle added back, its AUC rises by +0.0012, and boosting still passes the plan's rule.

**One part of the forecast changed.** Each line is the average change in forecast (d), then its average miss.

| | 24 months | 36 months |
|---|---|---|
| Charge-offs a tenth more likely in every period | 0.24 points, 1.04 points | 0.26 points, 1.38 points |
| Charge-offs a tenth less likely | -0.24 points, 0.86 points | -0.27 points, 1.21 points |
| Payoffs a fifth more likely | -0.09 points, 0.90 points | -0.14 points, 1.24 points |
| Payoffs a fifth less likely | 0.09 points, 0.97 points | 0.15 points, 1.32 points |
| Five more cents recovered per dollar charged off | -0.25 points, 0.87 points | -0.30 points, 1.21 points |
| Five fewer cents recovered | 0.25 points, 1.04 points | 0.30 points, 1.39 points |

## 7. Independent check in R

I wrote the loan endings, one lender's survival curves and the whole scorecard again in R, from the words of the [plan](plan.md) and the files as lenders sent them ([code and results](../validation)). The same project wrote both, so a mistake in the plan itself would pass.

99.999% of 29,886,757 loans end the same way in the same month. The 322 that don't are nearly all at Ally, which books the cost of a repossession as a charge-off. The largest gap between the two versions of Santander Drive's curves is under 0.000001 points, no scorecard weight differs by more than 0.00002 in log odds at any of the 10 refits, and no loan's chance by more than 0.00002 points. [One chart](figures/r_against_python.png) shows both versions of the curves.

The first comparison turned up five errors in the Python version, which are fixed (plan changes 40 to 43 and 45).

## 8. Limits

- Nobody outside the project has challenged the work. SR 26-2 makes that kind of challenge part of sound practice.
- One stretch of history, 2017 to 2026, with [stimulus payments and a jump in car prices](https://www.federalreserve.gov/econres/notes/feds-notes/rising-auto-loan-delinquencies-and-high-monthly-payments-20240926.html) in it.
- The loans were already approved, so the models can't say who should get one. They have not been tested for fair lending.
- Lender names are an input. The models learn a lender's record and don't explain it.
- Several choices were made after some results had been seen. The [plan](plan.md) lists 26 made after the full result.

## 9. Monitoring

| What | How often | Limit | Then |
|---|---|---|---|
| AUC inside a deal, newest deals to reach 24 months | Every six months, at the refit | Below 0.75 | Trace the inputs before scoring more deals |
| Charge-offs that happened over charge-offs expected, by half-year of sale | Same | Outside 0.75 to 1.33 | Show the level with a warning, use the ranking only |
| Open deals: average miss against the development factor | Weekly | Worse for two quarters running | Go back to the development factor |
| Share of results inside the ranges | Weekly | Below 60% | Redraw the ranges |
| A new filing | Weekly | Fails a check, such as a balance that grew | Left out, and listed with the reason |

These limits were set after the results were in. **The second is already broken:** 4 of 10 past half-years fell outside it. So the warning applies now. Use the loan models to rank loans, and don't rely on the level of loss they expect. A new lender, a new kind of loan or a new SEC form calls for a fresh look sooner.
