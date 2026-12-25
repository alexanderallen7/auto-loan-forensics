# The Power BI report

Four pages: an overview, a lender scorecard, one deal against its published loss, and pricing.

| File | What it is |
|---|---|
| `Auto_Loan_Report.pbix` | The finished report with its data inside. Open this one to look around. |
| `Auto_Loan_Report.pdf` | The four pages as they open. |
| `Auto_Loan_Report.pbip` | The same report as text files, so a change shows up in a diff. The model is in `Auto_Loan_Report.SemanticModel` (TMDL) and the pages are in `Auto_Loan_Report.Report` (PBIR). |
| `data/` | The eleven tables the report reads, as Parquet. dbt builds them and `python -m alf marts` copies them here. No row is about a single loan, and every group of loans started with at least 30. |
| `measures_checked.csv` | Every figure and chart point the report opens with, as the study has it and as Power BI's own engine worked it out. |

## Opening the project files

The `.pbip` holds no data, so it has to be told where the data is.

1. Open `Auto_Loan_Report.pbip` in Power BI Desktop. It is free and needs no account.
2. On the Home tab choose Transform data, then Edit parameters.
3. Set `Folder` to the full path of `powerbi/data` on your computer, with a backslash at the end, for example `C:\auto-loan-forensics\powerbi\data\`.
4. Choose OK, then Apply changes. The tables load in about 20 seconds.

## How the model is laid out

Four tables of facts sit in the middle: deal by month (`Deal months`), loans grouped by deal, rate and score (`Loan groups`), and cash by month for groups of loans (`Group cash` by rate and score, `Lender cash` by lender). Around them are the tables that describe them: `Deal`, `Lender`, `Kind of pool`, `Year sold`, `Date`, `Rate band` and `Score band`. Every relationship runs one way, from the description to the facts.

All 40 measures are in `Report measures`, in folders by subject, each with a sentence that says what it works out.

## Things to know when filtering

- A yearly return is left blank when fewer than 1,000 loans are behind a rate or score band, or fewer than 300 behind a lender.
- A few small groups of loans were put together with others in the same rate and score band so that no group has fewer than 30 loans. They show up under "Several lenders", so a lender's bands can add up to slightly less than its total.
- Loss against published covers deals whose lender published a loss, once they have 12 months of reports. It adds up dollars over old and new deals, so it is not the middle finished deal that the site quotes.
- A recovery rate counts the sale of the car, also where the lender books it as principal and writes off only the rest.
