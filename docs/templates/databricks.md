# The Databricks job and dashboard

The tables behind the site, the workbook and the Power BI report are built a second time on Databricks. [`databricks.yml`](../../databricks.yml) defines everything here as code: the storage, the job and the dashboard. A job set for every Monday runs four steps.

1. **Load.** [`load.sql`](../../databricks/load.sql) turns the uploaded files into tables: the loans, the deals' months and the published loss curves. Each table is made again from its files on every run, so a corrected file replaces the old rows. That is {{ r('databricks.loans') }} loans. The {{ r('data.loan_months_words') }} loan-months are added up by month, rate and credit score before they are sent, because the free edition has one small warehouse.
2. **dbt.** The same [dbt project](../../dbt) that runs in DuckDB on my laptop builds {{ r('databricks.models') }} tables and views and runs {{ r('databricks.tests') }} tests on them.
3. **Compare.** {{ holds(v('databricks.rows_apart') == 0, 'the tables match') -}}
[`compare.sql`](../../databricks/compare.sql) sets the {{ r('databricks.tables') }} final tables against the ones from DuckDB, row by row. All {{ r('databricks.rows') }} rows match.
4. **Returns.** [`returns.sql`](../../databricks/returns.sql) works out {{ r('databricks.returns') }} yearly returns in SQL, and each has to match the one from Python.

![The job after a run, with its four steps in green.](job_run.png)

I started this run by hand. The Monday schedule is on, and it works with the files I last uploaded from my laptop, because the free edition limits what a job can reach on the internet.

![How the tables depend on each other, from the loaded files to the final tables.](lineage.png)

## The dashboard

![Rates charged and kept, by interest rate, credit score and year of sale.](dashboard_returns.png)

![Deals still running: balances, late loans and losses against the published curves.](dashboard_open_deals.png)

The second page adds up dollars over deals that are still running. So its "loss against the published loss" is higher than the figure on the site's home page, which is for the middle deal among finished ones. Newer deals run closer to what their lenders assumed.
