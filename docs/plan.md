# Analysis plan

Written on December 24, 2026, before any analysis code and before any filing was loaded. Every
question, definition, threshold, date and decision rule below was fixed first. Anything changed
later goes in the amendment log at the end, and a change made after seeing a result is marked that
way.

## 1. What the project asks

Lenders bundle car loans into deals and sell bonds backed by them. Since late 2016 the SEC has
required the lender to file every loan in a registered deal, every month. This project follows
those loans and asks three questions.

1. **Did the interest rate cover the losses?** For loans whose rate was not subsidized, what yearly
   return was left after losses, and at what rate does charging more stop paying for the extra
   losses?
2. **Which loans go bad?** Using only what was known when the deal was sold, how well can a model
   rank and price the risk of a charge-off, and what does the lender's own rate add?
3. **Did the lender see it coming?** Many lenders publish the share of the pool they expect to
   lose. How close were they, and does a model do better than simple corrections of that number?

**What the data covers.** These are loans that lenders chose to sell in registered deals. Many
subprime deals are sold privately and never file loan data. Nothing here describes all car loans.

## 2. What had already been seen

These results were known before the plan was written. None of them can be called a discovery of this
project's tests.

- The outcomes of Exeter 2022-1 (net losses of 24.56% of the pool by October 2026) and Santander
  Drive 2022-1 (10.12% at its final report, against a published assumption of 18.00%).
- A first look at pricing in Exeter 2022-1: loans at 26% and up lost slightly more than they earned.
- The latest loss figures for Drive 2021-1, CarMax Select 2024-A, World Omni Select 2023-A, World
  Omni 2022-A, Volkswagen 2021-1, Ford 2022-A and Nissan 2022-A.
- Published assumptions for Santander Drive 2022-1, Bridgecrest 2024-1, CarMax 2022-1, GM Financial
  2022-1 and World Omni 2022-A, and the fact that Drive used 27% for five deals in a row.
- Cardo AI's finding that actual losses ran at a median of 0.56 of the published assumption around
  month 24.
- Headline readings in the description of LoanTape's benchmark files, seen while checking their
  license: 30-day delinquency of 6.35% across all loans in September 2026, 1.67% for prime and
  17.70% for subprime, and a cumulative net loss of 10.83% at month 36 for subprime loans made in
  the second quarter of 2022.

Added later the same day, when the first files had been loaded and before any analysis:

- Loss totals for 26 test deals, one from each lender, seen while the loader was being checked against
  the lenders' reports: Exeter 2022-1, Santander Drive 2022-1, Bridgecrest 2024-1, CarMax 2022-1, GM
  Financial 2022-1, Hyundai 2022-A, Drive 2021-1, AmeriCredit 2020-1, Carvana 2021-N1, CarMax Select
  2024-A, World Omni Select 2021-A, World Omni 2022-A, Toyota 2020-A, Honda 2020-1, Nissan 2020-A, Ford
  2020-A, Ally 2019-1, Capital One 2021-1, Mercedes-Benz 2020-1, Volkswagen 2020-1, BMW 2020-A, Fifth
  Third 2019-1, USAA 2019-1, California Republic 2018-1, Exeter Select 2025-1 and Porsche 2026-1. No
  definition or threshold was chosen by looking at them.

**The two case studies were picked after their outcomes were known.** Exeter 2022-1 and Santander
Drive 2022-1 are illustrations of a loss above and a loss below what might be expected. They are not
a sample, and the site says so.

## 3. Sources and their terms

Terms are read before a source is used, and this table is updated on the day they are read.

| Source | What comes from it | Terms | Read |
|---|---|---|---|
| SEC EDGAR | Loan files (Form ABS-EE, Exhibit 102), servicer comments (Exhibit 103), monthly deal reports (Form 10-D, Exhibit 99), prospectuses (Form 424B), the quarterly form index | The SEC allows scripted access. It asks for a declared user agent with a contact, no more than 10 requests a second in total, and downloading only what is needed. This project stays at 5. Information on sec.gov is public and may be copied or passed on without permission, with the SEC cited as the source. Its seal and logos may not be used. ([access rules](https://www.sec.gov/search-filings/edgar-search-assistance/accessing-edgar-data), [site policy](https://www.sec.gov/privacy)) | Dec 24, 2026 |
| U.S. Treasury, daily par yield curve | The 2-year yield on each deal's cutoff date | A work of the U.S. government. Treasury's page for these files posts no restriction on reuse. | Dec 24, 2026 |
| LoanTape, auto-abs-benchmarks | Monthly 30-day and 60-day delinquency rates, used only to cross-check this project's own rates | CC BY 4.0, stated in the repository's README. Credited on the methods page. | Dec 24, 2026 |

**Not used.** Rating agency websites (DBRS Morningstar, S&P, Moody's, Fitch, KBRA) are not read, and
no rating agency number appears anywhere in the project.

## 4. Which deals are in

The list is built from the SEC's quarterly form index, from the fourth quarter of 2016 to the day of
the download, by keeping every ABS-EE and ABS-EE/A filing and removing the second listing of the same
accession number.

**In:** deals backed by a fixed pool of retail car and light truck loans.

**Out:** leases, motorcycles, commercial mortgages and other asset types, dealer inventory loans, and
deals that keep buying new loans after they close. Each trust left out is counted by reason.

**A deal enters the results only if it reconciles to its own reports** (section 6). A deal that does
not is named on the methods page with the reason.

**Groups of lenders.** A deal's group comes from the balance-weighted average credit score of its
pool at cutoff, among loans with a score: below 620 is subprime, 620 to 679 is near-prime, 680 and up
is prime. The group is known on the day of the sale.

## 5. Definitions

**Time**

- **Cutoff date.** The date in the prospectus from which collections belong to the trust. It is time
  zero. Loans are often months old by then and had already survived that long, so no loan is counted
  as at risk before it.
- **Sale date.** The filing date of the final prospectus. "Known at the sale" means filed on or
  before that date.
- **Deal month.** Calendar months from the cutoff date to the end of a reporting period. The first
  period can cover more than one month and is given its true length.
- **Public date.** The date a filing was accepted by the SEC. A result counts as public on that date
  and not on the date the month ended.

**Loans**

- **The pool.** The loans in the final pool. When a launch-day filing holds a larger preliminary
  pool, the loan count in the first monthly report decides which file is the deal.
- **Charge-off.** The first month in which the loan file shows a positive charged-off principal
  amount, or a zero-balance code for a charge-off. Later charge-off amounts on the same loan are
  added to its loss.
- **Payoff.** The loan's balance reached zero without a charge-off: paid early or paid on schedule.
- **Left the pool another way.** Repurchased, replaced or transferred, by the zero-balance code.
- **Still open.** The last file shows a balance and the deal has ended or the data stops.
- **A loan that drops out of the file** is classified by its last record. Without a charge-off, a
  zero balance or a code, a loan whose last record was under 60 days late and whose next payment
  could have cleared it is a payoff. Any other is "unexplained," is counted, and is treated as still
  open at its last record.
- **Net loss.** Charged-off principal less recoveries, in dollars, from the cutoff date on.
- **60 days late.** The days-past-due field is 60 or more on a loan that has not been charged off.
- **Subsidized.** The "subvented" field marks a rate subsidy. The codes are read from the SEC's
  technical specification before any outcome is computed, and the exact rule is added here as an
  amendment marked "before results." The main pricing result uses loans with no subsidy of any kind.

**Bands.** Rate: two-point bands from under 4% to 28% and up. Credit score: under 500, 500 to 539,
540 to 579, 580 to 619, 620 to 659, 660 to 699, 700 to 739, 740 to 779, 780 and up, and no score.
Loan-to-value (amount financed over the vehicle value in the file): under 80%, 80 to 99, 100 to 119,
120 to 139, 140 and up. Loans with no score are their own group and are never filled in.

## 6. Checks against each deal's own reports

Each monthly report is matched by the label of a line and never by its number, because the numbers
move from month to month.

| Check | Passes when |
|---|---|
| Loans in the pool | Within 0.1% of the count in the first monthly report or the final prospectus |
| Charge-offs | Loan-file total through the last shared month within the larger of 1% of the report's total and 0.05% of the pool |
| Net loss | Loan-file total through the last shared month within the larger of 5% of the report's total and 0.10% of the pool |

The net loss check is looser because the loan file shows recoveries before costs and the monthly
report shows them after. Where a report never states one of the three, the deal is checked on the
others, and the methods page says which.

**Delinquency** is compared with LoanTape's monthly rates for the same score groups. A gap of more
than half a percentage point in any year is looked into and written up. It does not remove a deal.

**Units.** Every lender's rates, percentages and dates are checked for scale before use. A rate
filed as 21.3 is not the same as 0.213, and the parser refuses a file whose median rate falls
outside 0.1% to 35%.

## 7. Question 1: did the rate cover the losses?

**Sample.** Unsubsidized loans in deals that reconcile and are old enough to judge: at least 36
months of reports since cutoff, or ended.

**The return.** For each group of loans, the balance at cutoff is money out. Each month's interest,
principal and recoveries are money in, dated at the end of the reporting period. The yearly return is
12 times the monthly internal rate of return, which is the same convention as a loan's APR. A loan
that pays exactly as agreed earns its own rate.

- **Recoveries** are scaled, deal by deal, to the after-cost total in the deal's own reports. The
  unscaled version is reported beside it.
- **After the servicing fee.** The same return with the servicing fee in the file taken out of each
  month's cash.
- **What is left at the end.** Loans still open at the last report are valued at their balance if
  they are under 60 days late, and at the group's own recovery rate if they are 60 days late or
  more. Two checks bracket this: every open balance at full value, and open balances marked down by
  the group's loss per dollar of balance that left the pool over its last six months.
- **The yardstick** is the 2-year Treasury par yield on each deal's cutoff date, weighted by balance
  and converted to the same monthly convention. Two years is close to the average life of these
  pools.

**The cuts.** Interest rate, credit score, lender, year sold, new or used, and loan-to-value. No
group with fewer than 30 loans is shown.

**Where higher rates stop paying.** Two points are reported for each year of sale, using rate bands
with at least 1,000 loans.

- **The peak:** the rate band with the highest return after losses. Above it, a higher rate brought a
  lower return.
- **The break-even:** the lowest rate band from which every higher band returned less than the
  Treasury yield, if there is one.

**Did it move?** The peak and the break-even for deals sold in 2018 are compared with those for deals
sold in 2023. Intervals come from 1,000 redraws of whole deals. The answer is "yes" only if the 95%
interval of the difference leaves out zero. The comparison is repeated on lenders that sold deals in
both years, because the mix of lenders changes.

**What the return leaves out.** Lenders buy many subprime loans from dealers for less than their
face amount. The files do not show that discount, so the lender earned more than the loan's rate
says. This is written next to every return.

## 8. Question 2: which loans go bad?

**Target.** A charge-off within 24 months and within 36 months of the deal's cutoff date.

**Inputs.** Only fields in the loan file that was public at the sale, plus facts about the deal
itself: credit score and whether it is missing, interest rate, amount, original and remaining term,
months since the loan was made, balance left, payment-to-income, loan-to-value, vehicle value, new or
used, vehicle age, co-borrower, income and employment verification, state, days late at cutoff,
subsidy, and the lender. No economic data goes in. Every input carries the date it became public, and
the code refuses one dated after the sale.

**Four models, one framework.** Time is cut into three-month periods from the cutoff date. In each
period an open loan can be charged off, pay off, or stay open. Each model estimates the chance of the
first two, and the chance of a charge-off by month 24 or 36 is built up from both. A loan in a deal
that is called leaves the count at that point and is not treated as a good loan.

1. Credit score alone, in the bands above, with missing as its own group.
2. The lender's rate alone, in the bands above.
3. A logistic scorecard on binned inputs, with each bin's direction checked, that a bank could
   explain line by line.
4. Gradient boosting on the same inputs.

**Train on the past, test on the future.** Models are refit every January 1 and July 1, from January
1, 2020 to July 1, 2024. A refit uses only loan-periods whose filing was public before that date. It
is tested on deals sold in the six months that follow. Test deals for the 24-month target are those
sold from January 2020 with 24 months of reports, and for the 36-month target those with 36.

- Each training deal contributes the same number of loans, up to 10,000, drawn with a fixed seed.
- The gradient boosting settings are chosen once, from a small grid, by training on results public
  before July 1, 2019 and checking on results filed in the second half of 2019. They are then frozen.
- A loan that already appeared in an earlier deal is left out of the test set.

**Scoring.** The main score is the AUC inside each deal, averaged over deals, because a pooled AUC
mostly rewards telling a prime lender from a subprime one. Pooled AUC, log loss, Brier score and
calibration by tenth of predicted risk are reported beside it. Every interval comes from 1,000
redraws of whole deals.

**Decision rule.** Gradient boosting is called better than the scorecard only if the 95% interval of
the difference leaves out zero, in its favor, for both the within-deal AUC and the log loss, at both
24 and 36 months.

**In dollars.** Within each deal and rate band, test loans are sorted by the gradient boosting
model's 36-month risk into fifths. The safest and riskiest fifths are compared on net loss, on
interest less net loss, per $10,000 of balance at cutoff, and on yearly return.

**What the rate knows.** The two full models are refit without the interest rate. The loss in score
is what the rate adds. Then the rate is predicted from every other field within each lender, and
loans are sorted by how far the actual rate sits above or below that prediction. If the ones above go
bad more often, the lender priced something the file does not show.

## 9. Question 3: did the lender see it coming?

**What is forecast.** Each deal's cumulative net loss as a percentage of the pool at cutoff, at month
24, at month 36, and at the deal's last report if it has ended. The actual figure is the one in the
deal's own monthly report.

**Four forecasts, each as of the sale date.**

- **(a) The lender's published number**, turned into a monthly curve. The lender's own timing is used
  where the prospectus gives one. Where it gives only a lifetime number, the timing is the average of
  the timing curves published, by that date, for deals in the same credit group.
- **(b) That number, corrected.** Curve (a) is multiplied by the ratio of actual to published losses
  on the same lender's last four deals with at least 12 months of public results, each compared at
  its latest public age. With no such deal, (b) equals (a).
- **(c) The lender's own recent record.** The average actual loss at the same age on the same lender's
  last four deals to reach it by the sale date. If fewer than two had, deals with at least 12 months
  of results are used, each carried to that age with the timing curve from (a).
- **(d) The model** from question 2, added up over the pool. Expected loss is the chance of a
  charge-off in each period, times the loan's scheduled balance then, times one less the lender's
  recovery rate. The balance adjustment and the recovery rate come from results public at the refit
  date.

**Which deals count.** Deals sold from January 2020 that reconcile, publish a number and have reached
the age in question. All four forecasts are scored on the same deals. Deals whose lender publishes no
number are scored on (c) and (d) only, in a separate table.

**The rule, fixed in advance.** The error is the average absolute miss, in percentage points of the
pool. The model adds something at an age only if its average error is lower than both (b)'s and (c)'s
and the 95% interval of each difference leaves out zero. The overall answer is yes only if that holds
at both month 24 and month 36. Beating (a) alone does not count, because the published numbers are
known to run high.

**The intervals** come from a paired bootstrap by lender and quarter: lenders are redrawn, quarters of
sale are redrawn, and a deal's weight is the product of the two draws, 2,000 times. A version that
redraws lender-quarter cells is reported as a check.

**Updating with early results.** At months 6 and 12 each forecast is updated: actual losses so far,
plus the forecast for the months left times a factor between 1 and the deal's own ratio of actual to
forecast losses. The weight on the deal's ratio is picked from 0, 0.25, 0.5, 0.75 and 1 by the
smallest error on deals already public. The table shows the average error at sale, month 6 and month
12.

**Known trouble.** Stimulus payments in 2020 and 2021 and the jump in used-car prices cut losses well
below anything in the training data, and the years after went the other way. Errors are reported by
year of sale, and nothing is removed for being unusual.

**Open deals.** For every deal still reporting, the project stores a forecast with the date it was
made. It is built from small state files (balances by credit score band and days late, losses so far)
and a table of how much of each such balance was later lost, estimated from filings public at that
date. A stored forecast is never changed. As results arrive, a running score compares it with what
happened. That score is a record and not a test.

## 10. Reporting rules

- Every number on the site and in the README, the Excel file and the Power BI report comes from a
  registry that the code writes to RESULTS.md. The build fails when one does not match.
- **Too good to be true.** A within-deal AUC above 0.80, or a model error less than half of the best
  benchmark's, is treated as a bug until it has been traced. The first check is for information from
  after the sale.
- A null result is reported as plainly as a positive one.
- No loan-level row is published, and no group smaller than 30 loans is shown.
- No claim is made about race, ethnicity or any protected group. The files do not have them.
- A published loss assumption is an accounting input, required by the risk retention rules. It is not
  a promise. The wording is "losses ran above the lender's published assumption."
- Associations only. Nothing here shows what caused a loan to go bad.
- Prior work is credited on the methods page, and nothing is called new without a fresh search.

## Amendment log

Changes to anything above, in order. "Before results" means the change was made before the number it
affects had been computed.

| # | Date | Change | When | Why |
|---|---|---|---|---|
| 1 | Dec 24, 2026 | Section 5, subsidized. A loan counts as unsubsidized only when its one subsidy code is 0, "no subsidy." Code 1 (rate subsidy), 2 (cash rebate) and 98 (other), alone or together, count as subsidized. A loan with no code is "not stated." It is counted and left out of the main pricing result. | Before results | The rule was promised here once the SEC's technical specification had been read. A cash rebate changes what the rate means as much as a rate subsidy does. |
| 2 | Dec 24, 2026 | Section 5, score. Scores outside 250 to 900 are treated as missing. | Before results | Several lenders write 0 for a loan with no score, and Ford and Ally file commercial scores on another scale. |
| 3 | Dec 24, 2026 | Section 5, time. Month 1 is the first monthly file whose period ends after the cutoff date and falls mostly after it, whenever it was filed. Time zero for the cash is the date the opening balances show, which is the cutoff date for most deals and up to three weeks away from it for the rest. Deal age for losses still counts from the cutoff date. | Before results | Ford and Mercedes-Benz filed a deal's first month before the sale, Ally filed the cutoff state again after it, and Exeter's cutoff dates fall in the middle of a month while its files run by calendar month. |
| 4 | Dec 24, 2026 | Section 5, charge-off. A charge-off is $100 or more written off in total, or the charge-off code on a loan that still owed $100 or more, dated by the first month either is true. It stays dated there if the loan later comes back. | Before results | Lenders write off a few dollars as a loan pays off. In the 26 test deals, 98.8% of write-offs under $25 carry the code for a payoff, and 99.2% of those of $1,000 or more carry the code for a charge-off. |
| 5 | Dec 24, 2026 | Section 5, charge-off dollars. Each charge-off counts once. When a loan comes back with a balance, its charge-off is taken back in that month, and money first shown as a recovery and then booked again as payments counts once. | Before results | CarMax's files repeat the written-off amount in a later month. Santander's book the same money twice when a loan returns. The lenders' own reports count both once. |
| 6 | Dec 24, 2026 | Section 5, left the pool. A loan the lender buys back counts as paid at its balance. A loan taken out in a deal's last month counts as still open, because a called deal takes every loan out that way. | Before results | The files show the balance leaving and not the price. The deals' documents set the price at the balance. |
| 7 | Dec 24, 2026 | Section 6, units and columns. Before anything is added up, each deal's money columns are put on one meaning: recoveries filed as negatives are turned round (Capital One), losses filed after recoveries are split into the two (Ally, Fifth Third), repossession costs come off recoveries, and reversed payments come off principal. docs/data_notes.md lists each rule with the reports that settled it. | Before results | Lenders fill the same columns in different ways. Every rule was chosen by comparing a file with the lender's own report on the same months, and none by looking at a result. |
| 8 | Dec 24, 2026 | Section 6, checks. The charge-off total may match the report before or after returned loans are taken off. Where a loan file leaves out what the lender got for repossessed cars (Mercedes-Benz), net loss is not checked and recoveries come from the reports. A final report that prints zeros for a called pool is completed with its own charge-offs and recoveries for the month. | Before results | Some reports put returned loans on a line of their own. Mercedes-Benz 2020-1 reports $9.4 million of recoveries, and its loan file holds $4.9 million. |
| 9 | Dec 24, 2026 | Section 6, a new check. Each deal's balances have to add up: the opening balance less principal, losses and buybacks should equal the closing balance. The share of the pool left unexplained is recorded, and a deal above 0.5% is looked into. | Before results | The checks against the reports did not test principal, and an early version of the loader lost up to 5% of a pool's payments without failing them. |
| 10 | Dec 24, 2026 | Section 5, new loan numbers. When a lender changes its loan numbers partway through a deal, loans are matched by facts that never change: amount, dates, term, vehicle value, model year and score. | Before results | BMW did this in December 2023. |
| 11 | Dec 24, 2026 | Section 6, units and columns. AmeriCredit and GM Financial keep what repossessed cars sold for in a column apart from other recoveries, so the two are added up. | Before results | For the seven AmeriCredit deals and one GM Financial deal stored so far, the two columns together match the recoveries in the monthly reports within 0.03%. The recovery column alone is up to 62% short. |
| 12 | Dec 24, 2026 | Section 6, checks. The net loss check uses the sum of the report's monthly net losses where every month gives one, and the printed running total otherwise. Results still use the printed total, as section 9 says, and the difference is recorded for each deal. | Before results | On Santander's deals sold before 2020 the printed total also takes in a line called "Other Adjustments." No report explains it and no loan file shows it. It lowers the total by 0.7% to 1.7% of the pool. |
| 13 | Dec 24, 2026 | Section 7, did it move. In a year where even the highest rate band returned more than the Treasury yield, the break-even is set at 30% for the comparison. Differences are taken between the lower edges of the bands. | After a trial run of the code on 26 deals, before the full result | The plan did not say how to compare a year that has a break-even with one that has none. The trial held no deals sold in 2023, so it could not show the comparison. |
| 14 | Dec 24, 2026 | Section 8, model details. (a) Gradient boosting learns from every loan-period that ended in a charge-off or payoff, up to 600,000, and a random sample of up to 2 million others, each weighted back up to the full count. (b) The scorecard puts states in five groups by their charge-off rate in the training data, has a light pull toward zero on each bin, and gives a lender it has never seen the average of the lenders it has. (c) A deal is tested only if the loan file that describes it was public on the sale date and shows the balance the deal opened with. (d) Loans with no balance at cutoff are left out. | After a trial run of the code on 26 deals, before the full result | The plan did not go into this detail. The trial scored five deals: CarMax 2022-1, Exeter 2022-1, GM Financial 2022-1, Hyundai 2022-A and Santander Drive 2022-1. |
| 15 | Dec 24, 2026 | Section 8, what the rate knows. The step that predicts each loan's rate uses unsubsidized loans, lenders with at least three deals, and the month the loan was made as an added input. Each deal's rates are predicted from the lender's other deals. Loans are sorted into fifths inside each deal, and each fifth's charge-offs are set beside what the model without the rate expected. | After a trial run of the code on 26 deals, before the full result | A subsidized rate is not a price for risk, and market rates moved a lot between 2021 and 2023. In the trial only one deal, Santander Drive 2022-1, had enough sister deals to be used. |
| 16 | Dec 24, 2026 | Section 9, forecast details. (a) CarMax's yearly timing starts at the closing date, so its curve is moved by the days between cutoff and sale. (b) The correction is the sum of the actual shares over the sum of the published ones, across the four deals. (c) A deal that has ended stays at its final loss at every later age. A lender with no deal that has 12 months of results has no forecast (c), so its deal is counted and not scored. (d) The recovery rate is recoveries over charge-offs in reports public at the refit date, from the lender's last four deals with 12 months of them, or else from its credit group. For the updates, a forecast with fewer than ten earlier deals to learn from uses the weight picked for (b), and one half if (b) has too few as well. | After a trial run of the code on 26 deals, before the full result | The plan did not go into this detail. The trial could score one deal on all four forecasts, Santander Drive 2022-1, whose outcome was already known. |
| 17 | Dec 24, 2026 | Section 6, units and columns. Carvana's files up to December 2021 hold what a repossessed car sold for twice in the recovery column, so one is taken off. Carvana's reports print the cost of collecting recoveries on its own line, and that cost is added back before net loss is compared, because its loan files show recoveries before costs. The loan count and original pool are the ones most of a deal's reports give. | Before results | Counting the sale once matches Carvana 2020-P1's reported gross recoveries to the dollar in 12 of the 13 months. Drive 2018-1's reports carried another deal's loan count for a year. |
| 18 | Dec 24, 2026 | Section 7, servicing fee. The fee is the one the deal's monthly reports charge, and the one in the loan file where no report shows it. | Before results | Carvana 2020-P1's loan file says 4.5% and its reports charge 1.0%. World Omni Select's files say 1.0% and its reports charge 1.25%. The other lenders checked agree. |
| 19 | Dec 24, 2026 | Section 5, how loans end. A loan marked as bought back, sold or moved that carries on with a balance never left: the mark is dropped, the balance is put back, and what is missing from it counts as paid. An adjustment that no balance followed is dropped. A payoff that bounced is not the end of a loan; it is paid off once it has no balance for good. | Before results | Exeter 2021-1 marks 433 loans as bought back in its first month and shows them as usual from the second. Drive 2020-1 files the whole balance of 198 loans as adjustments in one month, and they carry on. After the change, the closing balance of all 64 deals stored so far matches the monthly report in every month, to within 0.002% of the pool. |
| 20 | Dec 24, 2026 | Section 9, open deals. The table holds the share of a balance written off and recovered over the next 3, 6, 12, 18, 24, 36 and 60 months, by credit group, credit score band, days late and deal age. It uses every third month of every deal, once the stretch ahead was public. Losses ahead are scaled by two ratios of actual to expected: the lender's deals over start months in the last two years, and the deal's own last 12 months. How far back the table looks (24 months, 48 or all) and how hard each ratio counts (0 to 1 in quarters) are picked by the lowest average miss 12 months ahead on forecasts made every January and July from July 2019 to July 2022, and scored on forecasts made from January 2024 on. The benchmark is a development factor: losses so far times what other deals in the credit group grew by from the same age. Both are stored for every open deal, and the running score compares them. | Before results | Section 9 described the method and left these details open. |
| 21 | Dec 24, 2026 | Section 6, units and columns. Where a deal's first file opens a loan at zero and brings its balance in as a negative adjustment, that adjustment is the loan's opening balance. | Before results | Fourteen Exeter deals sold from 2023 on file it that way. Added up, the balances brought in match the size of the pool in the first monthly report within 0.25%. |
| 22 | Dec 24, 2026 | Section 5, loan numbers. Two loans that share one masked number are told apart by the facts listed in change 10. A monthly file that holds a number not seen before is read again with those facts, and its loans are matched by them. A loan filing the SEC lists but does not serve as a separate file is read from the full text of the filing. | Before results | In Exeter 2024-1, 37 numbers each stand for two loans in the first three months, and a few hundred loans change their number in the next two. The first version of the loader lost them, which the check on charge-offs caught. |
| 23 | Dec 24, 2026 | Section 6, checks. The loan count passes when it is within 0.1% of the first monthly report, of the count most reports give, or of the prospectus. | Before results | Carvana 2022-P2's prospectus and first report give 25,052 loans, and its later reports print 24,150. |
| 24 | Dec 24, 2026 | Section 8, known at the sale. What a model may know about a loan comes from the file that listed it by the sale date: a launch file, or a first monthly file filed by then. A deal is tested when such a file lists at least three quarters of the final pool, and only the loans it lists are scored. This replaces part (c) of change 14. | After trial runs of the code on 26 and 64 deals, before the full result | Carvana and Exeter often filed the exact pool weeks after the sale, and a preliminary pool with most of the same loans before it. The first version of the rule left out 47 of the 176 deals stored so far, nearly all of them from those two lenders. No model had scored any of the deals this adds. |
| 25 | Dec 24, 2026 | Section 7, an addition. The return on loans with scores of 660 and up less the return on loans with scores under 620, in the same rate band, averaged over the bands with 1,000 loans of each. | After a trial run of the code on 64 deals, before the full result | The table of returns by score and rate was already planned. In the trial, its columns looked flat, and a page needs a number with an interval before it says anything about that. It is a description and not one of the plan's tests. |
| 26 | Dec 24, 2026 | Section 6, units and columns. BMW's adjustment column repeats principal that was paid early, so it is dropped. A loan whose whole balance leaves with no code, payment or loss counts as bought back. What is missing from a charged-off loan's balance, when the losses already match the reports, counts as paid. | Before results | The check in change 9 showed 21% of BMW 2018-A's pool unexplained. After the change it is 0.1%, and Ally's deals go from about 0.25% to 0.05%. |
| 27 | Dec 24, 2026 | Section 6, checks. A deal whose files list up to 0.5% fewer loans than its report passes the count when the loans still open at the end of its first month are the ones the report counts, within 0.01%. | Before results | Exeter's deals from 2025 on leave out loans that were gone before the first file was cut. In Exeter 2025-3 that is 104 of 49,284 loans, and the open loans match the report in every month. |
| 28 | Dec 24, 2026 | Sections 6, 7 and 9, a correction to change 12. The "Other Adjustments" line is what Santander paid for loans it had already charged off. Returns leave that money out, because it came from the lender and not from the loan, and are repeated with it counted as recoveries. Losses against the published number keep using the printed total, as section 9 says, and are repeated with those loans counted as losses. | After a trial run of the code on 64 deals, before the full result | Change 12 said no report explains the line. The cash section of the same reports does: in 1,606 of 1,612 months the line equals the principal paid on bought-back loans less the bought-back loans that were still in the pool. |
| 29 | Dec 24, 2026 | Section 5, loan numbers, an addition to change 10. The maturity month is no longer one of the facts that identify a loan, because an extension moves it. A launch file that numbers its loans another way is matched to the monthly files by the same facts. | After a trial run of the code on 64 deals, before the full result | BMW changed its loan numbers late in 2023 in three deals, and 1 to 11 loans a deal are left unmatched after the change. Nissan 2025-B's launch files share no loan number with its monthly files, and all 52,533 loans have the same facts. |
| 30 | Dec 24, 2026 | Section 5, the pool. Where the second monthly file lists over 2% more loans than the first, and a launch file lists over 99.9% of them, the second month's loans are the pool. For a loan the first month left out, what its balance fell by counts as principal, and interest for the month is worked out from its own rate. A filing made without its loan file is skipped when an amendment follows within 14 days. | After a trial run of the code on 64 deals, before the full result | World Omni 2024-A and GM Financial 2026-1 filed their first month on the smaller of two pools. World Omni's January file lists 32,406 of the 40,916 loans. The worked-out interest is $1.5 million and $1.4 million, about 0.1% of each pool. Hyundai 2026-B filed a month without its loan file and corrected it the same day. |
| 31 | Dec 24, 2026 | Section 5, money from before the cutoff. Where balances in the first month fall by more than 0.1% of the pool with no payment shown, the fall is taken off the opening balance and is not counted as cash. | After a trial run of the code on 64 deals, before the full result | Hyundai 2023-B and 2025-C show each loan from the first of the month and were cut off days into it. What was paid in those days went to Hyundai. It is $6.9 million and $17.4 million, and without it both pools match their first reports. |
| 32 | Dec 24, 2026 | Section 6, units and columns. BMW's principal is what the balance fell by. | After a trial run of the code on 64 deals, before the full result | BMW's principal column runs a few dollars off the change in balance on most loans, and about 0.4% of the pool too high in the first month. For June 2024, BMW 2024-A's file adds up to $143.0 million, its balances fell by $134.9 million, and its report shows $134.9 million. |
| 33 | Dec 24, 2026 | Section 6, checks. Where the prospectus is the only source of a loan count and its pool is larger than the one sold, the loans still open at the end of the first month are compared with the first report. | After a trial run of the code on 64 deals, before the full result | The prospectuses of Nissan 2018-C and 2019-A describe a pool cut a month before the one sold. Their loans match the first reports. |
| 34 | Dec 24, 2026 | Section 7, servicing fee. A first report that covers two months charges two months' fee. The fee comes from the later reports, or is shared over the months when there is only one report. | After a trial run of the code on 64 deals, before the full result | Three deals sold in the second half of 2026 showed 2% a year where the lender charges 1%. |
| 35 | Dec 24, 2026 | Counts quoted in changes 21, 26, 27 and 28, taken again on all 501 deals. 21: fourteen deals, three of them Exeter Select. 26: Ally's deals leave 0.05% to 0.19% of the pool unexplained. 27: five deals pass this way, three Exeter and two Exeter Select. 28: the line equals the difference to the dollar in all 1,651 months that have a figure, on 63 deals. | After a trial run of the code on 64 deals, before the full result | The first counts were taken on the deals stored at the time. On all 501 deals the balances now leave at most 0.23% of a pool unexplained, and every deal passes the checks in section 6. |
| 36 | Dec 24, 2026 | A figure in change 3, taken again on all 501 deals. The opening balances carry the cutoff date on 76% of deals and are up to 28 days from it on the rest: 28 days on Carvana 2024-P2, 27 on Carvana 2021-N4 and 2021-P1, 20 on Carvana 2022-P3, and 15 or fewer on every other deal. | After the full result | Change 3 said up to three weeks. The rule already used each deal's own date, so no number moves. |
| 37 | Dec 24, 2026 | Section 6, the comparison with LoanTape. It is made a second time with the file each lender puts up at the sale counted in, and both versions are shown. | After the full result | As planned, subprime loans 30 or more days late were 0.63 points apart in 2017, past the half point that gets a year looked into. LoanTape's totals fit a count that takes those files in. Counted that way the widest year is 0.17 points apart. No result here uses their rates. |
| 38 | Dec 24, 2026 | Section 9, open deals, an addition. The range around a forecast comes from the past date with the largest misses: for each date the middle 80% of misses is taken, and the range runs from the lowest of those to the highest. Deals in their first year and older deals each have their own. A miss is measured against the losses still to come plus 0.1 points of the pool, and the top never falls further out. The site shows how often a range drawn this way held on dates since 2024, using only what was known on each. | After the full result | The first version took the middle 80% of all past misses at once. Deals miss together, so on dates since 2024 it would have held for 51% of forecasts 12 months ahead, 31% at 24 months and 30% at the end. The new one held for 80%, 69% and 76%. Several versions were compared on those dates before this one was picked, so its figures flatter it a little. The forecasts did not change. |
| 39 | Dec 24, 2026 | Section 7, a clarification. The 36 months that make a deal old enough to judge are counted in monthly loan files, since the returns come from them. | After the full result | GM Financial and AmeriCredit file a month's loans before its report. GM Financial 2024-1 had 36 loan files and 35 reports on the study date, and it is counted. No number moves. |
| 40 | Dec 24, 2026 | Section 5, left the pool, a correction. Ford's, Ally's and Fifth Third's files mark a loan as bought back and go on showing its balance. That balance counts as paid, as change 6 says. Change 26 is put more exactly too: a loan whose balance goes to zero with no code and no loss counts as bought back when at least half of the balance, and at least $100, left with no payment to show. | After the full result | Found while writing the independent check in R. 12,083 loans had left with $238.9 million that nothing accounted for. Ford's reports show $182.0 million of purchases, and those loans had owed $181.8 million. Ford's return goes from 6.6% to 6.9% a year and Ally's from 6.2% to 6.4%. |
| 41 | Dec 24, 2026 | Section 5, a loan that drops out of the file, a correction. It was paid off in the first month it is missing, with a month's interest at its own rate, unless it was last seen 60 or more days late. Then it is unexplained. Its next payment is no longer asked about. A loan listed at the sale and in no monthly file is treated the same way. | After the full result | Four Honda files leave out the loans that paid off that month. The old rule called most of them unexplained and still open, so $27.3 million of payoffs was missing. Honda 2017-2's report for May 2020 shows $16.9 million of principal, its file shows $13.5 million, and the loans that vanished owed $3.3 million. |
| 42 | Dec 24, 2026 | Section 6, units and columns, a correction. CarMax and CarMax Select, December 2023 to September 2025: a loan that paid over $10 of principal and shows no interest gets interest at its own rate for the time since it last paid, 12 months at most. | After the full result | In those months the files leave the interest off about 6% of CarMax's paying loans and 10% of CarMax Select's. They add up to about 91% and 89% of the interest in the reports, against 99% before and after. With $169.2 million put back they reach 98% to 99%. CarMax's return goes from 6.9% to 7.0% a year. |
| 43 | Dec 24, 2026 | Change 3, time zero for the cash, a correction. It is the date the opening balances show, unless the cutoff date or the day before the first file begins comes at least three days closer to the length of the first period that its interest implies. | After the full result | A month's interest says how long the month was. The first period was off by more than three days on 51 of the 487 deals where this can be worked out, and by a whole month on four Carvana deals. 31 deals moved, and 24 are still off by that much, two of them by more than a week. |
| 44 | Dec 24, 2026 | Section 6, two more checks. Each loan's money is followed over its whole life: the opening balance less everything paid, lost or bought back, less what it still owed in the last file. A deal with more than 0.5% of its pool missing is looked into, as in change 9. And the interest in the loan files is held against the reports' line for interest, or against everything collected where a report has no such line. That one is shown and does not decide whether a deal passes, because lenders differ on extension fees and some first reports start in the middle of a month. | After the full result | The first would have caught changes 40 and 41, and the second change 42. With those made, 0.005% of all balances is missing, and 0.23% on the worst deal. The loan files of 440 deals hold $80.9 billion of interest and their reports show $80.7 billion. |
| 45 | Dec 24, 2026 | Section 8, how long a loan is followed, a correction. A loan taken out in a deal's last month counts as open to the end of that month, as change 6 says for the returns. One that left with no explanation counts as open in its last record. Both were cut off a month early. | After the full result | Found by the check in R. Every model was fit again on this and on changes 40 to 43. At 24 months 1,291 more loans are scored, 14,432,990 in all. The average AUC inside a deal stays at 0.811 for gradient boosting and 0.798 for the scorecard, and log loss goes from 0.1546 to 0.1545 for gradient boosting. The largest move is the average forecast for near-prime deals, from 7.68% to 7.42%. |
| 46 | Dec 24, 2026 | Section 5, score, a correction. Carvana's files from March 2026 on write two scores in one field, "VS 710, FICO 682". The FICO is read, as in its earlier files. A loan with only the other score has none. | After the full result | The number reader took the text for a blank, so four deals sold in 2026 had no scores and no forecast. Found by reading the lenders' own notes (Exhibit 103). The averages now match two prospectuses, 713 and 702. The deals are too young to be in the returns or the model tests. In the comparison in change 37, subprime loans 30 or more days late are now 0.25 points apart in 2026. LoanTape's totals fit a count without these deals, and without them the gap is 0.04. |
| 47 | Dec 24, 2026 | Section 5, late, a clarification. A loan is as late as its file says. At Ally, AmeriCredit, Ford, GM Financial, Hyundai, World Omni and World Omni Select, the count stops once the car has been taken back, in the files and in the reports, so their late loans read low. The size is measured and shown. | After the full result | Found the same way. Those loans come to between 0.06% of balances at Hyundai and 0.54% at AmeriCredit. On deals with 36 months of files, 89% of the loans concerned were charged off, nine in ten of them within three months. No number moves. |
| 48 | Dec 24, 2026 | Section 8, inputs of the scorecard. The plan gives the scorecard and gradient boosting the same inputs. The scorecard has 18 of the 20. It leaves out the months left to pay, which on 98% of loans is within two months of the length of the loan less its age, and the type of vehicle. | After the full result | A slip in the code, found while the validation report was being checked against it. The scorecard was fit again at all ten dates with both added back. Its average AUC inside a deal goes from 0.7982 to 0.7994 at 24 months and from 0.7993 to 0.8005 at 36, and gradient boosting still passes the rule. The site and the check in R use the scorecard with 18. |
| 49 | Dec 24, 2026 | Section 8, what the ranking is worth, a correction. The fifths are taken among loans whose rate was not subsidized, and only those are counted, as section 7 does for every return. | After the full result | The page said so and the code did not do it: 11,566,728 loans were counted and 6,804,575 should have been. Found in the final check of the whole project. The riskiest fifth's return less the safest's goes from -1.8 to -2.7 points, and its loss per $10,000 goes from $487 to $803 against $238 and $415 for the safest. No other number used them. |
| 50 | Dec 24, 2026 | Section 7, an addition. The return by rate band is worked out again without each lender in turn. Inside each lender with 10 deals and 1,000 loans in both groups, the loans above the level stretch are compared with its own loans in the best band. The comparison in change 25 is repeated inside each lender on the same terms. | After the full result | The final check of the whole project asked whether one lender makes the headline. It makes part of it. Exeter made 73% of the loans at 28% and up. Without it they returned 8.7% in place of 3.7%, and the best band is 22% to 24% in place of 16% to 18%. From 14% to 24% the return is level either way. The pages now say that it climbs to about 16% and stops there, and they name Exeter. No earlier number moves. |
| 51 | Dec 25, 2026 | Section 8, inputs, corrections. Every input is read from the one file that was public at the sale, and a blank in it is no longer filled from a later file. Where two files were public, the one that lists more of the pool is read. Days late come from that file also at six deals sold a month or more after their cutoff. Months left of zero or nothing are worked out from the loan's length and age. A forecast starts from the balance in that file, and the lender's usual share of a balance still owed at a charge-off uses only files filed by the refit's day. | After the full result | Found in the final check. Some balances and days late had come from files filed after the sale, on 31 deals, and in four deals the models had read the smaller of two pools and left out 15% to 21% of the loans. Every model was fit again. The average AUC inside a deal at 24 months goes from 0.8110 to 0.8112 for gradient boosting and from 0.7982 to 0.7984 for the scorecard, and the same settings were chosen. A new check replaces everything filed after each sale with random numbers and builds the inputs again, and they have to come out the same. They do for all 253 test deals. The first version of the code fails it. |
| 52 | Dec 25, 2026 | Section 6, units and columns, two corrections. Until September 2021 CarMax filed part of the principal that borrowers paid as an adjustment, and it now counts as paid. Carvana's files keep payments that were later cancelled, with an adjustment that takes them back, and those no longer count. | After the full result | Found in the final check, by rebuilding returns from the raw files and setting them against the reports. CarMax had $121.8 million of payments that no return counted, and $13.6 million of cancelled ones had counted as paid at Carvana. CarMax's return goes from 7.0% to 7.2% a year and Carvana's from 7.6% to 7.5%. The overall return goes from 7.76% to 7.79%, which still prints as 7.8%. |
| 53 | Dec 25, 2026 | Section 6, one more check. The principal in the loan files is held against the reports' line for principal. It is shown and does not decide whether a deal passes, because some first reports start in the middle of a month and some lenders book the sale of a repossessed car as principal. | After the full result | Change 44's check asks whether a balance is explained, and an adjustment explains one without any money coming in. It could not have caught change 52, and this one would have. On 481 deals the files hold $461.4 billion and the reports show $460.6 billion. |
| 54 | Dec 25, 2026 | Section 7, an addition. Every return is worked out a second time with loans the lender bought back at 60 or more days late valued as late loans are at the end, at the group's own recovery rate. The planned version, which counts the price that was paid, stays the main one. | After the full result | Lenders bought back $1.35 billion of loans this late at full price, 98% of it at Santander's two programs and most of it in months 4 to 6. That money came from the lender and not the borrower. Counted as late loans, the overall return goes from 7.8% to 7.6%, and 16% to 18% is still the best band. One planned answer changes: the break-even after the fee fell by 4 points between 2018 and 2023 (2 to 8) as planned, and by 2 (from down 6 to up 2) this way. So the pages do not call that shift a finding. |
| 55 | Dec 25, 2026 | Section 7, additions. Intervals are also taken with whole lenders redrawn in place of deals. The gap between each rate band and the best one is also taken inside one lender and year of sale, and so is the comparison of better and worse scores at the same rate. | After the full result | Deals from one lender are alike, so redrawing deals makes the intervals too narrow, and a gap between bands can come from which lenders are in them. For loans at 28% and up the interval goes from 1.3% to 6.2% out to 2.0% to 14.2%. Inside one lender and year those loans still returned 6.7 points less than the best band (1.1 to 8.0). A better score at the same rate went with 0.8 points less return overall (0.3 to 1.3) and 0.2 less inside one lender and year (from 0.9 less to 0.4 more). The pages now say chance could explain that one. |
| 56 | Dec 25, 2026 | Section 8, additions. The rate-only model is held against the score-only model on loans whose rate was not subsidized, for each credit group, with whole lenders redrawn. The AUC is also given for a charged-off loan picked at random from all of them, in place of the average over deals, and for lenders the model had not met. | After the full result | A subsidized rate says little about risk, and the average over deals puts a prime deal with few bad loans level with a subprime one with many. On all loans the rate beats the score by 0.015 in AUC, and that average hides the score winning in prime deals. Without subsidized loans the rate leads by 0.061 (0.029 to 0.093 with lenders redrawn): by 0.113 in subprime deals and 0.038 in prime ones. The score still wins at 3 of 22 lenders: Honda, Toyota and Volkswagen. The gradient boosting model's 0.811 is the average deal. In subprime deals, which hold 82% of the charge-offs, it is 0.705, and the pages now give both. |
| 57 | Dec 25, 2026 | Section 9, a correction. CarMax's prospectuses give a share for each year, and that timetable is for defaults. It was read as net losses. Recoveries now come off three months later, at the recovery rate the prospectus gives. The published loss for the life of the loans is unchanged. | After the full result | Found in the final check, from the words above the table. It touches 40 published curves, 38 at CarMax and two at CarMax Select. At 24 months the middle CarMax deal is at 0.93 of its published loss in place of 1.06, and 14 of 32 are above it in place of 19. Over all lenders, 48 of 256 deals are above at 24 months in place of 53, and the middle deal stays at 0.73. Of the finished deals it is still 6 of 171. The answer to question 3 does not change. |
| 58 | Dec 25, 2026 | Section 9, open deals, two corrections. A forecast made on a past day now uses only the monthly reports and loan files that had been filed by that day. It had used every month that was due by then, and some came in a few days later. Recoveries are put on the reports' basis with what the reports had shown by that day, and no longer with the deal's whole record. | After the full result | Found in the final check. No forecast on the site changes, because a stored forecast is never changed. The method's scores on past dates print the same, except that the interval for 24 months ahead now ends at +0.04 points in place of +0.03. For deals past their first year, the top of the range 24 months ahead now sits 1.43 times the expected further loss above the forecast, in place of 1.33. Forecasts made from here on use it. |
| 59 | Dec 25, 2026 | Section 9, two additions. Each deal with 12 months of reports is held against its published loss at its latest report, by year of sale. And deals with no published number, which the plan scores apart on (c) and (d) only, are also put together with the others. | After the full result | The planned test needs 24 months of reports and a published number. That leaves out the newest deals, and most of Exeter's, where the model does worst. The pages had not shown the planned table of deals without a number, and now they do. Of the 37 deals sold in 2025, 18 are above their published loss so far, against none of the 21 sold in 2017. On all 184 deals at 36 months the model missed by 1.53 points and the recent deals by 1.75 points, and the gap could be chance (-0.72 points to +0.35 points). It was too low on all 12 Exeter deals, by 9.40 points on average. The planned test and its answer stay as they were. |
| 60 | Dec 25, 2026 | Section 7 and the Power BI report, recovery rates. Where a recovery rate is shown, principal booked in the month a loan was charged off is added to both the recoveries and the charge-offs. | After the full result | Ford, BMW, Capital One, Fifth Third and Hyundai sell the car first and write off what is left, so their recovery rates looked far too low: 21.9% at Ford, and 61.6% with the sale counted. No loss or return moves, because they already counted that money. |
| 61 | Dec 25, 2026 | Section 8, three clarifications. The credit score goes into the score-only model and the scorecard in 17 bins, 20 points wide from 500 to 800, with a group of its own for no score, and not in the nine bands used for display. A quarter of a deal's life later than any in the training data takes the last known quarter's rate. A loan bought back before month 24 or 36 is left out of that test, because nobody can say how it would have ended. | After the full result | The code always did this and the plan did not say it. Found in the final check. No number moves. |

The website's pages were written against a trial run of the whole study on the first 64 deals stored, most
of them subprime. Nothing in this plan was changed because of what that run showed.
