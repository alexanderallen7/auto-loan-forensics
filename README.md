# Auto loan forensics

I followed the loans in every registered U.S. car loan deal since 2017, month by month, to answer three questions. Did the interest rate cover the losses? Which loans went bad? And did the lender see it coming?

**Live site: [alexanderallen7.github.io/auto-loan-forensics](https://alexanderallen7.github.io/auto-loan-forensics/)**

**The rate covered the losses, up to a point.** On the 11,782,702 loans old enough to judge and without a subsidized rate, the average rate was 11.3% a year and the return after losses was 7.8%, or 5.8% after the fee for servicing the loans. The return climbed with the rate until about 16%. Past that, the extra interest went to cover extra losses. Loans at 16% to 18% returned 11.3%, and loans at 28% and up returned 3.7%. One lender, Exeter, lent 73% of the money at those rates, and without it they returned 8.7%.

![Return after losses by interest rate. It climbs until about 16%, levels off, and falls at the highest rates.](docs/figures/returns_by_rate.png)

**The lender's rate says more than the credit score about which loans went bad.** Take two loans from one deal, one that went bad within two years and one that didn't. In subprime deals the credit score picks out the bad one 55% of the time, the interest rate 66%, and a model with everything in the file 70%. In prime deals those are 70%, 74% and 83%. Loans with subsidized rates aren't counted.

**Older deals lost less than their lenders assumed, and deals sold in 2025 are close to the assumed loss so far.** Of 171 finished deals with a published loss assumption, 6 lost more than the lender assumed for their age. Of the 37 sold in 2025 that have a year of reports, 18 are above it so far.

**My loan model did not clearly beat a simple average.** Its forecasts on the day of the sale missed by less than the lenders' published numbers. The plan also asked for a clear win over the average of each lender's recent deals, and it didn't get one, so I report that as a null. It missed by the most at Exeter, a lender that test mostly leaves out.

These are loans that lenders chose to sell in registered deals. Many subprime deals are sold privately and never file, so none of this describes all car loans.

## What it's built from

Since late 2016, lenders have had to file every loan in a registered deal with the SEC, every month.

| | |
|---|---|
| Deals | 501, sold from January 20, 2017 to November 23, 2026 by 26 lender programs |
| Loans | 29.9 million, worth $690.3 billion when the deals were sold |
| Loan-month records | 739.2 million, from 20,013 loan files |
| Monthly reports read | 18,923 |
| Deals that match their own monthly reports | 501 of 501 |

## What's here

**The website** has a page for each lender, a record for each deal, a picker that shows the return for a lender, year and credit score, and a forecast for each deal that is still running. A job set for every week reads the new filings, moves the forecasts on and scores the old ones. Two deals can be replayed month by month. I picked those two after I knew how they turned out.

![Exeter 2022-1 replayed month by month: its loans as a grid of squares, and its losses climbing far above two forecasts from the day of the sale. My loan model's is the lower one.](docs/figures/replay.gif)

**The [Excel model](excel/Auto_Loan_Deal_Model.xlsx)** holds 501 deals. Pick one and the workbook follows: losses against the published curve, the pool's cash month by month, two worse cases, and the loss at which each class of bonds stops being paid in full. The yellow cells are inputs, and the pages around them are live formulas. I ran every deal through the same model in Python, and across 36,344 numbers the widest gap was less than a cent. The payment order is simpler than a real trust's and pays bonds off sooner, so those losses read a little high.

![The deal page of the Excel model, with Santander Drive 2022-1 and the downside case picked.](docs/figures/excel.png)

**The [Power BI report](powerbi)** has four pages: an overview, a lender scorecard, one deal against its published loss, and pricing. It's saved as a project in text files, a `.pbix` and a [PDF](powerbi/Auto_Loan_Report.pdf).

![The overview page of the Power BI report.](docs/figures/power_bi.png)

**The Databricks job** loads the tables, builds them with [dbt](dbt), tests them, and checks that they match the same dbt project run in DuckDB on my laptop. All 11 final tables matched, 367,391 rows in all. It's scheduled for every Monday (the picture shows a run I started by hand) and feeds a [dashboard](docs/databricks/dashboard_returns.png). The workspace is the free edition with one small warehouse, so I send it every loan but not every loan-month: those 739.2 million rows are added up by month, rate and credit score first.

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
- Lenders bought $1.4 billion of these loans back at full price when they were already 60 or more days late, nearly all of it Santander. I count that as paid. Counted as late loans, the 7.8% would be 7.6%, and the site shows the results both ways.
- One stretch of history, 2017 to 2026, and the years differ. Among loans without a subsidized rate, those in deals sold in 2020 lost 2.8% of the money lent, and those in deals sold in 2022 lost 7.8%.
- A published loss assumption is an accounting input and not a promise.
- These are patterns. The files don't say why a loan went bad.
- Nobody outside the project has reviewed the models. The plan and the first results are from the same day, and only the project's own history shows which came first.

## Run it yourself

You need Python 3.11. The full run downloads about 126 GB from the SEC and keeps about 15 GB of tables. Rebuilding the workbook also takes Excel on Windows, and the R check takes R. The SEC asks for a contact address with every request, so set `SEC_CONTACT` first.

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

The loan files, reports and prospectuses come from [SEC EDGAR](https://www.sec.gov/edgar) and the yields from the [U.S. Treasury](https://home.treasury.gov/). [LoanTape](https://loantapedata.com) publishes delinquency benchmarks from the same files [under CC BY 4.0](https://github.com/wardera/auto-abs-benchmarks), and I used them only to check mine. The pattern in the first chart isn't new: Heitfield and Sabarwal found it in subprime loan pools in 2004. The [methods page](https://alexanderallen7.github.io/auto-loan-forensics/methods.html) lists that and other earlier work.
