# Model validation report: charge-off and loss models for car loans

| | |
|---|---|
| Models | A loan scorecard, gradient boosting on the same loans, a loss forecast on the day a deal is sold, and a loss forecast for deals still running |
| Data and version | {{ r('data.deals') }} deals, {{ r('data.loans_words') }} loans, filings to {{ r('data.last_filing') }} |
| Standard followed | [SR 26-2](https://www.federalreserve.gov/supervisionreg/srletters/sr2602.htm), Revised Guidance on Model Risk Management, April 17, 2026. It replaced SR 11-7 |
| Owner | Alex Allen. Nobody outside the project has reviewed the models |

**Conclusion.** {{ holds(v('model.24.boosted.auc') > 0.75 and v('model.24.scorecard.auc') > 0.75, 'the loan models rank risk well') -}}
The two loan models rank risk well inside a deal, and they did so on {{ r('model.24.deals') }} deals sold after they were fit. The level of losses is less dependable. {{ holds(v('model.24.year.2020.boosted.expected') > 1.33 * v('model.24.year.2020.actual') and v('model.24.year.2022.boosted.expected') < 0.75 * v('model.24.year.2022.actual'), 'the models were too high on 2020 deals and too low on 2022 deals') -}}
They expected too many charge-offs on deals sold in 2020 and too few on deals sold in 2022. {{ holds(not v('foresight.model_adds'), 'the loss forecast did not pass its test') -}}
The loss forecast at the sale did not pass the test the plan set for it. All four are fit for research and for explaining past deals. None is fit for approving or pricing a loan, or for buying a bond.

## 1. Purpose

SR 26-2 calls a model a complex quantitative method that applies statistical, economic or financial theory to turn data into estimates. These four qualify. The yearly returns on the site don't: they are arithmetic on payments already made.

The models answer two research questions. Could the loans that were charged off be told apart from the others on the day of the sale? And would they have forecast a deal's losses better than the lender's published number? No money, loan or price depends on them, so exposure is nil and materiality is low. A lender or investor who acted on them would raise both, and would need more than this report.

SR 26-2 is written mainly for banks with over {{ cited('$30 billion') }} in assets and sets no enforceable standard. It is used here as a form to follow.

## 2. Data

Lenders file every loan in a registered deal with the SEC each month. {{ holds(v('data.deals_reconciled') == v('data.deals'), 'every deal reconciles') -}}
The files of all {{ r('data.deals_reconciled') }} deals agree with the trusts' own monthly reports on loan counts, charge-offs and net losses, within limits fixed beforehand. The money adds up too: {{ r('crosscheck.missing.share') }} of the opening balances has nothing to show for it, and {{ r('crosscheck.missing.worst') }} on the worst deal.

- **What is in it.** Loans that had been approved, kept for a while and picked for a public deal. Many subprime deals are sold privately and never file.
- **Inputs.** {{ r('stress.inputs') }} facts about each loan, from a file that was public by the day of the sale. Loans added later are not scored.
- **Outcome.** A charge-off is {{ cited('$100') }} or more written off. A loan bought back counts as open until then.
- **Gaps.** Scores are missing most at Ford, Drive and Santander Drive. A missing value is its own group and is never filled in.

## 3. Method and assumptions

Each loan is followed in three-month periods from the cutoff. In each period it can be charged off, pay off or stay open. The scorecard is a logistic model on {{ r('stress.scorecard_inputs') }} of the inputs in groups, with groups that run the wrong way joined. The boosted model uses the same loans and periods and all {{ r('stress.inputs') }} inputs. Both are refit every six months on results that were public that day. The forecast at the sale adds up each loan's chance of a charge-off times its scheduled balance, the lender's usual share of that balance still owed, and one less the lender's recent recovery rate.

| Assumption | Why | If it is wrong |
|---|---|---|
| The next three years will look like the ones before | No forecast of jobs or car prices goes in, because one made at the time would be needed | Ranking holds, the level drifts. It happened twice, as the results below show |
| Recoveries stay near the lender's last {{ r('rule.recent_deals') }} deals | They differ far more between lenders than between loans | The sensitivity table below |
| A new lender behaves like the average one | It has no history | Its first deals' forecasts would be furthest off |
| Loans in a deal rise and fall together | They share a lender and a date | Intervals redraw whole deals, or lenders and quarters, and not loans |

## 4. Benchmarks

The loan models are held against the credit score alone and the lender's own interest rate alone, fit the same way. The forecast at the sale is held against (a) the lender's published loss assumption, (b) that number corrected for how the lender's last deals turned out, and (c) the average of the lender's recent deals. Forecasts for open deals are held against a development factor, the usual actuarial method.

## 5. Out-of-time results

Every deal below was sold in the six months after a refit. The models had seen none of its loans.

| Charged off within 24 months | AUC inside a deal | Log loss | Expected | Happened |
|---|---|---|---|---|
{% for m, name in (('score', 'Credit score alone'), ('rate', 'Interest rate alone'), ('scorecard', 'Scorecard'), ('boosted', 'Gradient boosting')) %}
| {{ name }} | {{ r('model.24.' + m + '.auc') }} | {{ r('model.24.' + m + '.log_loss') }} | {{ r('model.24.' + m + '.expected') }} | {{ r('model.24.actual') }} |
{% endfor %}

{{ holds(v('model.boosting_better'), 'boosting beats the scorecard by the rule') -}}
Boosting beats the scorecard by {{ r('model.24.boosted_vs_scorecard.auc') }} in AUC ({{ r('model.24.boosted_vs_scorecard.auc_low') }} to {{ r('model.24.boosted_vs_scorecard.auc_high') }}). That passes the plan's rule and is a small gain for a model that is harder to explain. The plan treats an AUC above {{ r('rule.too_good_auc') }} as a bug until traced. {{ holds(v('trace.filed_by_the_sale') == v('trace.deals') and (v('trace.everyone.shuffled') - 0.5) | abs < 0.01, 'the trace found nothing from after the sale') -}}
The trace found every input in a file public by the sale, and an AUC of {{ r('trace.everyone.shuffled') }} once outcomes were shuffled. With everything that changes after a loan is made hidden, it is still {{ r('trace.everyone.without_moving') }}.

The level was off by year. On deals sold in 2020, {{ r('model.24.year.2020.boosted.expected') }} of loans were expected to be charged off and {{ r('model.24.year.2020.actual') }} were. For 2022 it was {{ r('model.24.year.2022.boosted.expected') }} and {{ r('model.24.year.2022.actual') }}. AUC was {{ r('model.24.year.2020.boosted.auc') }} and {{ r('model.24.year.2022.boosted.auc') }}.

| Average miss, net loss as a share of the pool | 24 months | 36 months |
|---|---|---|
{% for f, name in (('a', '(a) Published number'), ('b', '(b) Published, corrected'), ('c', "(c) Lender's recent deals"), ('d', '(d) Loan model')) %}
| {{ name }} | {{ r('foresight.24.' + f + '.error') }} | {{ r('foresight.36.' + f + '.error') }} |
{% endfor %}
| (d) less (c), 95% interval | {{ r('foresight.24.d_less_c.two_way_low') }} to {{ r('foresight.24.d_less_c.two_way_high') }} | {{ r('foresight.36.d_less_c.two_way_low') }} to {{ r('foresight.36.d_less_c.two_way_high') }} |

{% for t in ('24', '36') %}{% for f in 'abc' %}{{ holds(v('foresight.' + t + '.d.error') < v('foresight.' + t + '.' + f + '.error'), 'the loan model has the smallest average miss at both ages') }}{% endfor %}{% endfor %}
The loan model has the smallest miss at both ages ({{ r('foresight.24.deals') }} and {{ r('foresight.36.deals') }} deals). The plan asked for a clear win over (b) and (c) at both, and the interval against (c) at 24 months takes in zero. **So the result is reported as a null.**

For open deals, forecasts made each quarter since 2024 missed by {{ r('open.month12.miss') }} a year later on average, against {{ r('open.month12.benchmark') }} for the development factor. {{ holds(v('open.month12.bias') < 0 and v('open.month24.bias') < 0, 'open deals forecasts ran low') -}}
They ran low, by {{ r('open.month12.bias_size') }} a year out and {{ r('open.month24.bias_size') }} two years out. Ranges meant to hold {{ cited('80%') }} of the time held {{ r('open.held.month12.share') }} and {{ r('open.held.month24.share') }}.

## 6. Sensitivity

**One lender left out at a time.** The gap in AUC between boosting and the scorecard stays between {{ r('stress.without_one.auc.low') }} and {{ r('stress.without_one.auc.high') }}. The loan model's miss less (c)'s runs from {{ r('stress.without_one.d_less_c_24.low') }} (without {{ r('stress.without_one.d_less_c_24.low_without') }}) to {{ r('stress.without_one.d_less_c_24.high') }} (without {{ r('stress.without_one.d_less_c_24.high_without') }}) at 24 months.

{{ holds(v('stress.every_input.24.boosted_auc_low') > 0 and v('stress.every_input.24.boosted_log_loss_high') < 0 and v('stress.every_input.36.boosted_auc_low') > 0 and v('stress.every_input.36.boosted_log_loss_high') < 0, 'boosting still passes against a scorecard with every input') -}}
**The two inputs the scorecard leaves out.** With months left to pay and type of vehicle added back, its AUC rises by {{ r('stress.every_input.24.gain') }}, and boosting still passes the plan's rule.

**One part of the forecast changed.** Each line is the average change in forecast (d), then its average miss.

| | 24 months | 36 months |
|---|---|---|
{% for c, name in (('charge_offs_up', 'Charge-offs a tenth more likely in every period'), ('charge_offs_down', 'Charge-offs a tenth less likely'), ('payoffs_up', 'Payoffs a fifth more likely'), ('payoffs_down', 'Payoffs a fifth less likely'), ('recoveries_up', 'Five more cents recovered per dollar charged off'), ('recoveries_down', 'Five fewer cents recovered')) %}
| {{ name }} | {{ r('stress.24.' + c + '.moves') }}, {{ r('stress.24.' + c + '.error') }} | {{ r('stress.36.' + c + '.moves') }}, {{ r('stress.36.' + c + '.error') }} |
{% endfor %}

## 7. Independent check in R

I wrote the loan endings, one lender's survival curves and the whole scorecard again in R, from the words of the [plan](plan.md) and the files as lenders sent them ([code and results](../validation)). The same project wrote both, so a mistake in the plan itself would pass.

**Where they agree.** {{ r('validation.endings.same') }} of {{ r('validation.endings.loans') }} loans end the same way in the same month. The largest gap between the two versions of Santander Drive's curves ({{ r('validation.curves.loans') }} loans) is {{ r('validation.curves.worst_gap') }}. Fit again at all {{ r('validation.weights.refits') }} dates, no scorecard weight differs by more than {{ r('validation.weights.worst_gap_off') }} in log odds, no loan's chance by more than {{ r('validation.scores.worst_gap_loan') }}, and AUC is the same to three decimals on {{ r('validation.scores.deals') }} deals. [One chart](figures/r_against_python.png) shows both versions of the curves.

**Where they differ.** {{ r('validation.endings.apart') }} loans, nearly all at Ally. The file books a repossession's cost as part of the charge-off on a loan that owed a few dollars. R calls that a charge-off, Python a payoff, and the money is the same.

**What the first comparison changed.** The two versions disagreed on some loans, which led me to follow every loan's money from start to finish. Together these turned up five errors in the Python version, now fixed (plan changes {{ cited('40 to 43 and 45') }}): buyback money and payoffs that were never counted, interest CarMax's files leave out, the wrong length for some deals' first month, and loans the models stopped following a month early. R was changed three times: inputs are rounded to four bytes as Python stores them, a balance under {{ cited('$100') }} that vanishes is no longer a buyback, and a loan bought back in the first month has no time at risk.

## 8. Limits

- Nobody outside the project has challenged the work. SR 26-2 makes that kind of challenge part of sound practice.
- One stretch of history, 2017 to 2026, with [stimulus payments and a jump in car prices](https://www.federalreserve.gov/econres/notes/feds-notes/rising-auto-loan-delinquencies-and-high-monthly-payments-20240926.html) in it.
- The loans were already approved, so the models can't say who should get one. They have not been tested for fair lending.
- Lender names are an input. The models learn a lender's record and don't explain it.
- Several choices were made after some results had been seen. The [plan](plan.md) lists {{ r('plan.changes_full') }} made after the full result.

## 9. Monitoring

The limits here were set after the results were in, so passing them on past years proves little.

| What | How often | Limit | Then |
|---|---|---|---|
| AUC inside a deal, newest deals to reach 24 months | Every six months, at the refit | Below {{ r('stress.watch.auc') }} | Trace the inputs before scoring more deals |
| Charge-offs that happened over charge-offs expected, by half-year of sale | Same | Outside {{ r('stress.watch.ratio_low') }} to {{ r('stress.watch.ratio_high') }}. {{ r('stress.watch.tripped') }} of {{ r('stress.watch.half_years') }} past half-years were | Show the level with a warning, use the ranking only |
| Open deals: average miss against the development factor | Weekly, on the site | Worse for two quarters running | Go back to the development factor |
| Share of results inside the ranges | Weekly | Below {{ r('stress.watch.range') }} | Redraw the ranges |
| A new filing | Weekly | Balance off its report by over half a percent, scores missing on over half the loans, or a balance that grew | Left out, and listed with the reason |

New lenders, new kinds of loans and changes to the SEC's form call for a fresh look outside this schedule.
