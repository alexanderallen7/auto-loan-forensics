# Auto loan forensics

I followed the loans in every registered U.S. car loan deal since 2017, month by month, to answer three questions. Did the interest rate cover the losses? Which loans went bad? And did the lender see it coming?

**Live site: [{{ cited('alexanderallen7.github.io/auto-loan-forensics') }}]({{ site.url }})**

{{ holds(v('pricing.all.top_band_return') < v('pricing.all.flat_low') and v('pricing.top_lender.without.top_band_return_high') < v('pricing.top_lender.without.same_band_return'), 'the highest rates did not earn the most, with or without the lender that made most of those loans') -}}
**The rate covered the losses, up to a point.** On the {{ r('pricing.all.loans') }} loans old enough to judge and without a subsidized rate, the average rate was {{ r('pricing.all.charged') }} a year and the return after losses was {{ r('pricing.all.return') }}, or {{ r('pricing.all.after_fee') }} after the fee for servicing the loans. The return climbed with the rate until about {{ r('pricing.all.best_band_floor') }}. Past that, the extra interest went to cover extra losses. Loans at {{ r('pricing.all.best_band') }} returned {{ r('pricing.all.best_band_return') }}, and loans at {{ r('pricing.all.top_band') }} returned {{ r('pricing.all.top_band_return') }}. One lender, {{ r('pricing.top_lender.name') }}, lent {{ r('pricing.top_lender.share') }} of the money at those rates, and without it they returned {{ r('pricing.top_lender.without.top_band_return') }}.

![Return after losses by interest rate. It climbs until about {{ r('pricing.all.best_band_floor') }}, levels off, and falls at the highest rates.](docs/figures/returns_by_rate.png)

{% set u = 'model.unsubsidized.24.' %}
{{ holds(v(u + 'by_lender_low') > 0 and v(u + 'subprime.rate_vs_score') > v(u + 'prime.rate_vs_score') > 0, "without subsidized loans, the lender's rate ranks loans better than the credit score") -}}
**The lender's rate says more than the credit score about which loans went bad.** Take two loans from one deal, one that went bad within two years and one that didn't. In subprime deals the credit score picks out the bad one {{ r(u + 'subprime.score.auc_words') }} of the time, the interest rate {{ r(u + 'subprime.rate.auc_words') }}, and a model with everything in the file {{ r(u + 'subprime.boosted.auc_words') }}. In prime deals those are {{ r(u + 'prime.score.auc_words') }}, {{ r(u + 'prime.rate.auc_words') }} and {{ r(u + 'prime.boosted.auc_words') }}. Loans with subsidized rates aren't counted.

{% set done = 'foresight.actual_over_published.end.' %}
{% set newer = 'foresight.now.years.2025.' %}
{{ holds(v(done + 'median') < 0.6 and v(done + 'above') < 0.1 * v(done + 'deals') and 0.9 < v(newer + 'median') < 1.1 and 0.4 * v(newer + 'deals') < v(newer + 'above') < 0.6 * v(newer + 'deals'), 'finished deals lost far less than their lenders assumed, and the 2025 deals are close to it') -}}
**Older deals lost less than their lenders assumed, and deals sold in 2025 are close to the assumed loss so far.** Of {{ r(done + 'deals') }} finished deals with a published loss assumption, {{ r(done + 'above') }} lost more than the lender assumed for their age. Of the {{ r(newer + 'deals') }} sold in 2025 that have a year of reports, {{ r(newer + 'above') }} are above it so far.

{{ holds(not v('foresight.model_adds') and v('foresight.24.d.error') < v('foresight.24.a.error') and v('foresight.36.d.error') < v('foresight.36.a.error'), 'the loan model missed by less than the published numbers and did not pass the test set for it') -}}
**My loan model did not clearly beat a simple average.** Its forecasts on the day of the sale missed by less than the lenders' published numbers. The plan also asked for a clear win over the average of each lender's recent deals, and it didn't get one, so I report that as a null. It missed by the most at {{ r('foresight.everyone.36.worst.name') }}, a lender that test mostly leaves out.

These are loans that lenders chose to sell in registered deals. Many subprime deals are sold privately and never file, so none of this describes all car loans.

## What it's built from

Since late 2016, lenders have had to file every loan in a registered deal with the SEC, every month.

| | |
|---|---|
| Deals | {{ r('data.deals') }}, sold from {{ r('data.first_sale') }} to {{ r('data.last_sale') }} by {{ r('data.lenders') }} lender programs |
| Loans | {{ r('data.loans_words') }}, worth {{ r('data.pool') }} when the deals were sold |
| Loan-month records | {{ r('data.loan_months_words') }}, from {{ r('data.loan_files') }} loan files |
| Monthly reports read | {{ r('data.reports') }} |
| Deals that match their own monthly reports | {{ r('data.deals_reconciled') }} of {{ r('data.deals') }} |

## What's here

**The website** has a page for each lender, a record for each deal, a picker that shows the return for a lender, year and credit score, and a forecast for each deal that is still running. A job set for every week reads the new filings, moves the forecasts on and scores the old ones. Two deals can be replayed month by month. I picked those two after I knew how they turned out.

![Exeter 2022-1 replayed month by month: its loans as a grid of squares, and its losses climbing far above two forecasts from the day of the sale. My loan model's is the lower one.](docs/figures/replay.gif)

**The [Excel model](excel/Auto_Loan_Deal_Model.xlsx)** holds {{ r('excel.deals') }} deals. Pick one and the workbook follows: losses against the published curve, the pool's cash month by month, two worse cases, and the loss at which each class of bonds stops being paid in full. The yellow cells are inputs, and the pages around them are live formulas. I ran every deal through the same model in Python, and across {{ r('excel.proved.numbers') }} numbers the widest gap was {{ r('excel.proved.worst') }}. The payment order is simpler than a real trust's and pays bonds off sooner, so those losses read a little high.

![The deal page of the Excel model, with Santander Drive 2022-1 and the downside case picked.](docs/figures/excel.png)

**The [Power BI report](powerbi)** has four pages: an overview, a lender scorecard, one deal against its published loss, and pricing. It's saved as a project in text files, a `.pbix` and a [PDF](powerbi/Auto_Loan_Report.pdf).

![The overview page of the Power BI report.](docs/figures/power_bi.png)

**The Databricks job** loads the tables, builds them with [dbt](dbt), tests them, and checks that they match the same dbt project run in DuckDB on my laptop. {{ holds(v('databricks.rows_apart') == 0, 'the tables match') -}}
All {{ r('databricks.tables') }} final tables matched, {{ r('databricks.rows') }} rows in all. It's scheduled for every Monday (the picture shows a run I started by hand) and feeds a [dashboard](docs/databricks/dashboard_returns.png). The workspace is the free edition with one small warehouse, so I send it every loan but not every loan-month: those {{ r('data.loan_months_words') }} rows are added up by month, rate and credit score first.

![The Databricks job after a run, with its four steps in green.](docs/databricks/job_run.png)

**The [validation report](docs/model_validation.md)** covers the models the way a bank's reviewers would. It includes an [independent version in R](validation) of the loan histories, one lender's survival curves and the whole scorecard.

## How the numbers are checked

- Each deal's loan files have to match the trust's own monthly reports on loan counts, charge-offs and net losses. A deal that doesn't is left out and named.
- A model sees only what a file that was public by the day of the sale says about a loan. One check replaces everything filed later with random numbers and makes sure no input changes.
- Every result quoted on the site, in the workbook and on this page comes from [RESULTS.md](RESULTS.md), which the code writes. The build stops if one doesn't match. The tables behind the charts are in [`site/data/csv`](site/data/csv).
- I wrote the [plan](docs/plan.md) before any analysis code. It names the results I had already seen, lists every change since with the reason, and says which ones came after I had seen results.
- The tests run on small sample files and never call the SEC.

## Limits

- These are returns on the loans and not lenders' profits. They leave out what a lender paid a dealer for a loan, what it paid to borrow, and late fees.
- Lenders charge riskier borrowers more, so none of this shows what a higher rate does to one borrower.
- Lenders bought {{ r('pricing.late_buybacks.amount') }} of these loans back at full price when they were already 60 or more days late, nearly all of it Santander. I count that as paid. Counted as late loans, the {{ r('pricing.all.return') }} would be {{ r('pricing.late_buybacks.return') }}, and the site shows the results both ways.
- One stretch of history, 2017 to 2026, and the years differ. Among loans without a subsidized rate, those in deals sold in 2020 lost {{ r('pricing.year.2020.loss_share') }} of the money lent, and those in deals sold in 2022 lost {{ r('pricing.year.2022.loss_share') }}.
- A published loss assumption is an accounting input and not a promise.
- These are patterns. The files don't say why a loan went bad.
- Nobody outside the project has reviewed the models. The plan and the first results are from the same day, and only the project's own history shows which came first.

## Run it yourself

You need Python {{ cited('3.11') }}. The full run downloads about {{ r('data.downloaded') }} from the SEC and keeps about {{ cited('15 GB') }} of tables. Rebuilding the workbook also takes Excel on Windows, and the R check takes R. The SEC asks for a contact address with every request, so set `SEC_CONTACT` first.

```
python -m venv .venv
.venv/Scripts/python -m pip install -c constraints.txt -e ".[dev,excel]"
python -m venv .venv-dbt
.venv-dbt/Scripts/python -m pip install -r requirements-dbt.txt
.venv/Scripts/python -m pytest
.venv/Scripts/python -m alf all
```

On macOS and Linux it's `.venv/bin/python`. `python -m alf update` does the weekly refresh. Each step has its own command too, such as `python -m alf pricing`, and `python -m alf --help` says what each one does. The site can be rebuilt from the files here, with no downloads: `python -m alf site`.

| Folder | What's in it |
|---|---|
| `src/alf` | The code: downloads, parsing, returns, models, the site |
| `docs` | The [plan](docs/plan.md), a [primer](docs/primer.md) on car loan deals, [data notes](docs/data_notes.md), the validation report and [charts](docs/figures) |
| `site` | Page templates and the summary data behind them |
| `dbt`, `databricks` | The tables for Power BI and Databricks |
| `excel`, `powerbi`, `validation` | The workbook, the report and the R check |
| `live` | What the weekly job last read, forecast and scored |

## Credit

The loan files, reports and prospectuses come from [SEC EDGAR](https://www.sec.gov/edgar) and the yields from the [U.S. Treasury](https://home.treasury.gov/). [LoanTape](https://loantapedata.com) publishes delinquency benchmarks from the same files [under CC BY 4.0](https://github.com/wardera/auto-abs-benchmarks), and I used them only to check mine. The pattern in the first chart isn't new: Heitfield and Sabarwal found it in subprime loan pools in {{ cited('2004') }}. The [methods page]({{ site.url }}methods.html) lists that and other earlier work.
