# Model validation report: charge-off and loss models for car loans

| | |
|---|---|
| Models | A loan scorecard, gradient boosting on the same loans, a loss forecast on the day a deal is sold, and a loss forecast for deals still running |
| Data and version | {{ r('data.deals') }} deals, {{ r('data.loans_words') }} loans, filings to {{ r('data.last_filing') }}. Model code at commit {{ r('model.version') }} |
| Standard followed | [SR 26-2](https://www.federalreserve.gov/supervisionreg/srletters/sr2602.htm), Revised Guidance on Model Risk Management, April 17, 2026. It replaced SR 11-7 |
| Owner | Alex Allen. Nobody outside the project has reviewed the models |

{% set u = 'model.unsubsidized.24.' %}
**Conclusion.** {{ holds(v('model.24.boosted.auc') > 0.75 and v('model.24.scorecard.auc') > 0.75 and v('model.24.group.subprime.boosted.auc') < 0.75, 'the loan models rank risk well, and less well in subprime deals') -}}
The two loan models rank risk well inside a deal, on {{ r('model.24.deals') }} deals sold after they were fit, and less well in subprime deals, where most charge-offs are. The level of losses is less dependable. {{ holds(v('model.24.year.2020.boosted.expected') > 1.33 * v('model.24.year.2020.actual') and v('model.24.year.2022.boosted.expected') < 0.75 * v('model.24.year.2022.actual'), 'the models were too high on 2020 deals and too low on 2022 deals') -}}
They expected too many charge-offs on 2020 deals and too few on 2022 deals. {{ holds(not v('foresight.model_adds'), 'the loss forecast did not pass its test') -}}
The loss forecast at the sale did not pass the test the plan set for it. All four are fit for research and for explaining past deals. None is fit for approving or pricing a loan, or for buying a bond.

## 1. Purpose

SR 26-2 calls a model a complex quantitative method that applies statistical, economic or financial theory to turn data into estimates. These four qualify. The yearly returns on the site don't: they are arithmetic on payments already made.

The models answer two research questions. Could the loans that were charged off be told apart from the others on the day of the sale? And would they have forecast a deal's losses better than the lender's published number? No money or loan depends on them, so materiality is low. SR 26-2 is written mainly for banks with over {{ cited('$30 billion') }} in assets and is used here as a form to follow.

## 2. Data

{{ holds(v('data.deals_reconciled') == v('data.deals'), 'every deal reconciles') -}}
Lenders file every loan in a registered deal with the SEC each month. The files of all {{ r('data.deals_reconciled') }} deals agree with the trusts' own monthly reports on loan counts, charge-offs and net losses, within limits fixed beforehand. Interest is within {{ r('crosscheck.interest.gap') }} of the reports and principal within {{ r('crosscheck.principal.gap') }}.

- **What is in it.** Loans that had been approved, kept for a while and picked for a public deal. Many subprime deals are sold privately and never file.
- **Inputs.** {{ r('stress.inputs') }} facts from a file that was public by the day of the sale: rate, amount, length, months since it was made, months left, share still owed, payment against income, loan against car value, the car's value, age, type and whether it was used, credit score, co-borrower, income and job checks, state, days late, subsidy, and lender. Loans added later are not scored.
- **Outcome.** A charge-off is {{ cited('$100') }} or more written off. {{ r('model.24.left_out') }} loans bought back before month 24 are left out of that test, {{ r('model.24.left_out_late') }} of them already 60 or more days late. Nobody can say how they would have ended.
- **Gaps.** Scores are missing most at Ford, Drive and Santander Drive. A missing value is its own group and is never filled in.

## 3. Method and assumptions

Each loan is followed in three-month periods from the cutoff. In each it can be charged off, pay off or stay open. The scorecard is a logistic model on {{ r('stress.scorecard_inputs') }} of the inputs in groups. Risk has to rise with the rate, the length, the payment, the loan against the car's value, days late, the car's age and a used car, and fall with the score and a co-borrower. Groups that run the wrong way are joined. The boosted model uses the same loans and all {{ r('stress.inputs') }} inputs. Both are refit every six months on results that were public that day. The forecast at the sale adds up each loan's chance of a charge-off times its scheduled balance, the lender's usual share of that balance still owed, and one less the lender's recent recovery rate.

| Assumption | Why | If it is wrong |
|---|---|---|
| The next three years will look like the ones before | Doing better takes a forecast of jobs and car prices | Ranking holds, the level drifts. It happened twice, as shown below |
| Recoveries stay near the lender's last {{ r('rule.recent_deals') }} deals | They differ more between lenders than between loans | The loss forecast moves, as shown below |
| A new lender behaves like the average one | It has no history | The level would be off. So far it was close, as shown below |
| Loans in a deal rise and fall together | They share a lender and a date | Intervals redraw whole deals, or lenders and quarters |

## 4. Benchmarks

The loan models are held against the credit score alone and the lender's own rate alone, fit the same way. The forecast at the sale is held against (a) the lender's published loss assumption, (b) that number corrected for how the lender's last deals turned out, and (c) the average of the lender's recent deals. Forecasts for open deals are held against a development factor, the usual actuarial method.

## 5. Out-of-time results

Every deal below was sold in the six months after a refit, and the models had seen none of its loans.

| Charged off within 24 months | AUC inside a deal | Subprime | Prime | Log loss | Expected | Happened |
|---|---|---|---|---|---|---|
{% for m, name in (('score', 'Credit score alone'), ('rate', 'Interest rate alone'), ('scorecard', 'Scorecard'), ('boosted', 'Gradient boosting')) %}
| {{ name }} | {{ r('model.24.' + m + '.auc') }} | {{ r('model.24.group.subprime.' + m + '.auc') }} | {{ r('model.24.group.prime.' + m + '.auc') }} | {{ r('model.24.' + m + '.log_loss') }} | {{ r('model.24.' + m + '.expected') }} | {{ r('model.24.actual') }} |
{% endfor %}

{{ holds(v('model.boosting_better'), 'boosting beats the scorecard by the rule') -}}
Boosting beats the scorecard by {{ r('model.24.boosted_vs_scorecard.auc') }} in AUC ({{ r('model.24.boosted_vs_scorecard.auc_low') }} to {{ r('model.24.boosted_vs_scorecard.auc_high') }}). That passes the plan's rule and is a small gain for a model that is harder to explain. Subprime deals hold {{ r('model.24.group.subprime.share_of_bad') }} of the charge-offs, so for a bad loan picked at random boosting's AUC is {{ r('model.24.boosted.auc_by_bad') }}.

**Look-ahead.** {{ holds(v('trace.nothing_later') == v('trace.deals') and v('trace.filed_by_the_sale') == v('trace.deals'), 'no input came from after the sale') -}}
The plan treats an AUC above {{ r('rule.too_good_auc') }} as a bug until traced. An early version did read some balances and days late from files filed after the sale. Now everything filed later is replaced with random numbers, the inputs are built again, and they must not change. They don't, in all {{ r('trace.nothing_later') }} test deals. With everything that moves after a loan is made hidden, AUC is still {{ r('trace.everyone.without_moving') }}.

**Fit.** On loans they learned from, boosting has an AUC of {{ r('model.trained.boosted.auc') }} and the scorecard {{ r('model.trained.scorecard.auc') }}. Boosting expected {{ r('model.24.boosted.tenth10.predicted') }} of the riskiest tenth of loans to be charged off, and {{ r('model.24.boosted.tenth10.actual') }} were. {% for k in range(1, 6) %}{{ holds((v('model.24.boosted.tenth' ~ k ~ '.predicted') - v('model.24.boosted.tenth' ~ k ~ '.actual')) | abs < 0.0015, 'expected and actual are close in the safest half') }}{% endfor %}
In the safest half the two are never more than about a tenth of a point apart.

**The level.** On deals sold in 2020, {{ r('model.24.year.2020.boosted.expected') }} of loans were expected to be charged off and {{ r('model.24.year.2020.actual') }} were. For 2022 it was {{ r('model.24.year.2022.boosted.expected') }} and {{ r('model.24.year.2022.actual') }}. AUC held, at {{ r('model.24.year.2020.boosted.auc') }} and {{ r('model.24.year.2022.boosted.auc') }}.

**Drift and new lenders.** {{ holds(v('model.drift.count') == 0 and v('model.drift.top1.name') == 'Interest rate' and v('model.drift.rate.most') > v('model.drift.limit') and v('model.drift.income_check.most') > v('model.drift.limit') and [v('model.drift.amount.most'), v('model.drift.vehicle_age.most'), v('model.drift.left_share.most'), v('model.drift.vehicle_value.most'), v('model.drift.since_made.most'), v('model.drift.term.most'), v('model.drift.used.most')] | max < v('model.drift.limit'), 'no input moved far on average, and only the rate and the income check did at one refit') -}}
Between training and test, none of the scorecard's {{ r('model.drift.inputs') }} inputs besides the lender averages a population stability index over {{ r('model.drift.limit') }}, the usual mark of a large shift. The interest rate ({{ r('model.drift.rate.most') }}) and the income check ({{ r('model.drift.income_check.most') }}) passed it at one refit each. {{ holds((v('model.24.new_lenders.boosted.expected') / v('model.24.new_lenders.actual') - 1) | abs < 0.15, 'the level was close at lenders new to the model') -}}
{{ r('model.24.new_lenders.deals') }} test deals came from lenders the models had never seen. There, {{ r('model.24.new_lenders.boosted.expected') }} of loans were expected to be charged off and {{ r('model.24.new_lenders.actual') }} were.

| Average miss, net loss as a share of the pool | 24 months | 36 months | 36 months, every deal |
|---|---|---|---|
{% for f, name in (('a', '(a) Published number'), ('b', '(b) Published, corrected'), ('c', "(c) Lender's recent deals"), ('d', '(d) Loan model')) %}
| {{ name }} | {{ r('foresight.24.' + f + '.error') }} | {{ r('foresight.36.' + f + '.error') }} | {% if f in 'cd' %}{{ r('foresight.everyone.36.' + f + '.error') }}{% endif %} |
{% endfor %}
| (d) less (c), 95% interval | {{ r('foresight.24.d_less_c.two_way_low') }} to {{ r('foresight.24.d_less_c.two_way_high') }} | {{ r('foresight.36.d_less_c.two_way_low') }} to {{ r('foresight.36.d_less_c.two_way_high') }} | {{ r('foresight.everyone.36.d_less_c.two_way_low') }} to {{ r('foresight.everyone.36.d_less_c.two_way_high') }} |

{% for t in ('24', '36') %}{% for f in 'abc' %}{{ holds(v('foresight.' + t + '.d.error') < v('foresight.' + t + '.' + f + '.error'), 'the loan model has the smallest average miss at both ages') }}{% endfor %}{% endfor %}
The loan model has the smallest miss at both ages ({{ r('foresight.24.deals') }} and {{ r('foresight.36.deals') }} deals). The plan asked for a clear win over (b) and (c) at both, and the interval against (c) at 24 months takes in zero. **So the result is reported as a null.** The last column adds deals whose lender publishes no number, {{ r('foresight.everyone.36.deals') }} in all. {{ holds(v('foresight.everyone.36.worst.d.bias') < -0.05 and v('foresight.everyone.36.worst.d.error') > v('foresight.everyone.36.worst.c.error'), 'the model was far too low at its worst lender') -}}
The model does worst there on {{ r('foresight.everyone.36.worst.name') }}'s {{ r('foresight.everyone.36.worst.deals') }}, too low by {{ r('foresight.everyone.36.worst.d.error') }} on average.

For open deals, forecasts made every January and July since 2024 missed by {{ r('open.month12.miss') }} a year later on average, against {{ r('open.month12.benchmark') }} for the development factor. {{ holds(v('open.month12.bias') < 0 and v('open.month24.bias') < 0, 'open deals forecasts ran low') -}}
They ran low, by {{ r('open.month12.bias_size') }} a year out and {{ r('open.month24.bias_size') }} two years out. Ranges meant to hold {{ cited('80%') }} of the time held {{ r('open.held.month12.share') }} and {{ r('open.held.month24.share') }}.

## 6. Sensitivity

**One lender left out at a time.** The gap in AUC between boosting and the scorecard stays between {{ r('stress.without_one.auc.low') }} and {{ r('stress.without_one.auc.high') }}. The loan model's miss less (c)'s runs from {{ r('stress.without_one.d_less_c_24.low') }} (without {{ r('stress.without_one.d_less_c_24.low_without') }}) to {{ r('stress.without_one.d_less_c_24.high') }} (without {{ r('stress.without_one.d_less_c_24.high_without') }}) at 24 months.

{{ holds(v('stress.every_input.24.boosted_auc_low') > 0 and v('stress.every_input.24.boosted_log_loss_high') < 0 and v('stress.every_input.36.boosted_auc_low') > 0 and v('stress.every_input.36.boosted_log_loss_high') < 0, 'boosting still passes against a scorecard with every input') -}}
**The two inputs the scorecard leaves out.** With months left and type of vehicle added back, its AUC rises by {{ r('stress.every_input.24.gain') }}, and boosting still passes the plan's rule.

**One part of the forecast changed.** Each line is the average change in forecast (d), then its average miss.

| | 24 months | 36 months |
|---|---|---|
{% for c, name in (('charge_offs_up', 'Charge-offs a tenth more likely in every period'), ('charge_offs_down', 'Charge-offs a tenth less likely'), ('payoffs_up', 'Payoffs a fifth more likely'), ('payoffs_down', 'Payoffs a fifth less likely'), ('recoveries_up', 'Five more cents recovered per dollar charged off'), ('recoveries_down', 'Five fewer cents recovered')) %}
| {{ name }} | {{ r('stress.24.' + c + '.moves') }}, {{ r('stress.24.' + c + '.error') }} | {{ r('stress.36.' + c + '.moves') }}, {{ r('stress.36.' + c + '.error') }} |
{% endfor %}

## 7. Independent check in R

I wrote the loan endings, one lender's survival curves and the whole scorecard again in R, from the words of the [plan](plan.md) and the files as lenders sent them ([code and results](../validation)). The same project wrote both, so a mistake in the plan itself would pass.

{{ r('validation.endings.same') }} of {{ r('validation.endings.loans') }} loans end the same way in the same month. The {{ r('validation.endings.apart') }} that don't are nearly all at Ally, which books the cost of a repossession as a charge-off. The largest gap between the two versions of Santander Drive's curves is {{ r('validation.curves.worst_gap') }}, no scorecard weight differs by more than {{ r('validation.weights.worst_gap_off') }} in log odds at any of the {{ r('validation.weights.refits') }} refits, and no loan's chance by more than {{ r('validation.scores.worst_gap_loan') }}. [One chart](figures/r_against_python.png) shows both versions of the curves.

The first comparison turned up five errors in the Python version, which are fixed (plan changes {{ cited('40 to 43 and 45') }}).

## 8. Limits

- Nobody outside the project has challenged the work. SR 26-2 makes that kind of challenge part of sound practice.
- One stretch of history, 2017 to 2026, with [stimulus payments and a jump in car prices](https://www.federalreserve.gov/econres/notes/feds-notes/rising-auto-loan-delinquencies-and-high-monthly-payments-20240926.html) in it.
- The loans were already approved, so the models can't say who should get one. They have not been tested for fair lending.
- Lender names are an input. The models learn a lender's record and don't explain it.
- Several choices were made after some results had been seen. The [plan](plan.md) lists {{ r('plan.changes_full') }} made after the full result.

## 9. Monitoring

| What | How often | Limit | Then |
|---|---|---|---|
| AUC inside a deal, newest deals to reach 24 months | Every six months, at the refit | Below {{ r('stress.watch.auc') }} | Trace the inputs before scoring more deals |
| Charge-offs that happened over charge-offs expected, by half-year of sale | Same | Outside {{ r('stress.watch.ratio_low') }} to {{ r('stress.watch.ratio_high') }} | Show the level with a warning, use the ranking only |
| Open deals: average miss against the development factor | Weekly | Worse for two quarters running | Go back to the development factor |
| Share of results inside the ranges | Weekly | Below {{ r('stress.watch.range') }} | Redraw the ranges |
| A new filing | Weekly | Fails a check, such as a balance that grew | Left out, and listed with the reason |

{{ holds(v('stress.watch.tripped') > 0, 'the level broke its limit in the past') -}}
These limits were set after the results were in. **The second is already broken:** {{ r('stress.watch.tripped') }} of {{ r('stress.watch.half_years') }} past half-years fell outside it. So the warning applies now. Use the loan models to rank loans, and don't rely on the level of loss they expect. A new lender, a new kind of loan or a new SEC form calls for a fresh look sooner.
