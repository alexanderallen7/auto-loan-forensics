# Data notes

What the filings hold, how lenders differ, and every rule used to put them on one meaning. Each rule
names the filing that settled it. No rule was chosen by looking at a result: the test was always
whether the loan file, read that way, matches the lender's own monthly report.

The code is in `src/alf/ingest/loans.py` (reading), `src/alf/ingest/rules.py` (meaning) and
`src/alf/ingest/deal_months.py` (the comparison).

## 1. What is read

| Filing | What it gives | How it is read |
|---|---|---|
| Form ABS-EE, Exhibit 102 | One row for every loan, every month | The zip in the filing's folder holds the data twice, as `.txt` and `.xml`. Only the list at its end and the `.xml` entry are fetched. If the zip fails, the XML file is read, and if that is listed but not served, the full text of the filing. Ally 2017-4 has a filing listed under the trust whose files sit only in the folder of the company that set it up, so the other filers' folders are tried last. |
| Form 10-D, Exhibit 99 | The lender's monthly report for the whole deal | Matched by the label on a line and never by its number, because the numbers move. |
| Form 424B | The prospectus: cutoff date, size, published loss assumption | The sentence behind each number is stored with a link. |

Nothing raw is kept. Each file's SHA-256 is recorded and its contents go straight into Parquet. Loading
every deal read about 85 GB, and the tables take 15 GB.

The list of deals comes from the SEC's quarterly form indexes, from the fourth quarter of 2016 on. A
filing is listed once for the trust and again for the company that set it up, so filings are counted by
accession number.

## 2. Which loans are in a deal

- **Launch files.** Some deals file twice at launch, and one of the two is a preliminary pool. Exeter
  2022-1 has files of 56,067 and 41,259 loans, and Santander Drive 2022-1 has 106,810 and 78,284. The
  smaller number is the deal in both. The first monthly file settles it.
- **Pools that changed before closing.** Exeter 2023-1 listed 31,374 loans at launch and 31,903 in its
  first month. The first month is the pool. What a model may know about a loan comes only from a file
  that listed it by the sale date, so the loans added later are not scored.
- **Exact pools filed late.** Carvana and Exeter often filed the exact pool weeks after the sale.
  Exeter 2023-2 was sold on May 15, 2023 and filed its exact pool on June 27. A preliminary file with
  33,115 of the 33,361 loans was public before the sale, and that is the one the models use.
- **Loans gone before the first file.** Up to 2% of a Carvana pool, and under 1% of most Exeter pools,
  paid off or was bought back between the cutoff and the first file. They count as open at the balance
  the launch file gives, or not at all if no file gives one. Five Exeter and Exeter Select deals sold in
  2025 and 2026 are 0.1% to 0.2% short of the reported count for this reason. The loans still open at
  the end of the first month are exactly the ones the report counts, so those deals pass.
- **A first month filed on the smaller of two pools.** World Omni 2024-A's January 2024 file lists 32,406
  of the deal's 40,916 loans, and GM Financial 2026-1's first file does the same. Their launch files list
  both pools. The second month's loans are the pool. For the 8,140 and 6,254 loans the first month left
  out, what their balance fell by counts as principal ($8.2 million and $4.5 million) and the month's
  interest is worked out from each loan's own rate ($1.5 million and $1.4 million).
- **Launch files that are not the deal's pool.** Santander Drive 2022-3 filed only a larger preliminary
  pool, 93,367 loans against 74,114. Exeter 2025-3's one launch file is the pool of 2025-2.
- **What was public by the sale.** For 470 of the 501 deals, a file public by the sale date lists over 99.9% of the
  final pool. For four it lists none of it: Ally 2017-1, Ford 2017-A, California Republic 2017-1 and
  Exeter 2025-3. Those four are left out of the models' tests.
- **A month without its loan file.** Hyundai 2026-B filed one on December 17, 2026 and corrected it the
  same day. The corrected filing is the one read.
- **Which files are months of the deal.** The cutoff date decides, and not the filing date. Ford 2020-A
  filed its first month before the sale. Mercedes-Benz 2020-1 did too, and then filed one file for two
  months. Ally 2019-1 filed the state at the cutoff again after the sale. Drive 2017-3 labels its launch
  file with the whole of September 2017 although its cutoff was September 10. Its closing balance is
  the one in the prospectus, so it is read as the pool and not as a month.

## 3. Loan numbers

- **BMW** changed its loan numbers late in 2023, in 2020-A, 2022-A and 2023-A. Loans are matched by facts
  that never change: amount, month made, term, car value, model year and score. The maturity month is not
  one of them, because an extension moves it. After the change 1, 11 and 1 loans are left without a match.
- **Nissan** 2025-B numbers its loans one way in its launch files and another way every month after. No
  number is shared, and all 52,533 loans have the same facts.
- **Exeter** masks part of each number, and different loans can end up with the same one. In Exeter
  2024-1, 37 numbers each stand for two loans in the first three months. Month 4 brings 36 new numbers
  and month 5 another 265, for loans that were there before. They are told apart and matched by the
  same facts. An early version of the loader lost them and the charge-off check failed by 0.58%.
- A loan can appear in a second deal after its first one is called. The models drop the second copy
  from the training data. Loans are recognized by the same facts.

## 4. One meaning for each money column

| Lender | What the file does | What is done | What settled it |
|---|---|---|---|
| Capital One | Recoveries are negative | Turned round | Report 3,816,851 against file -3,816,851 |
| Ally, Fifth Third | Charge-offs are net of recoveries | Split into the balance written off and what came back | Ally's file total 8,506,332 against a reported net loss of 8,506,932. Fifth Third's equals its reported net loss, 7,802,449 |
| AmeriCredit, GM Financial | Sale proceeds are in a column of their own | Added to recoveries | AmeriCredit 2017-1 in 2017: 1,240,865 + 16,743,466 against 17,977,363 reported, and as close in 2018, 2019 and 2020 |
| Most others | Sale proceeds are in both columns, and a repossession's cost is a negative amount | Only the cost comes off recoveries, unless the recovery column already has it | Monthly reports |
| Carvana, to December 2021 | Each car sale is in the recovery column twice | One is taken off | Carvana 2020-P1 then matches its reported gross recoveries to the dollar in 12 of 13 months. December 2021: 172,324 - 108,530 = 63,794. From January 2022 the raw column matches |
| CarMax | A written-off amount is shown again in a later month | Counted once | CarMax 2022-1: 82.5 million written off, 25.7 million of it shown again |
| Santander, Drive | Money on a returned loan is booked as a recovery and again as payments | Counted once | A recovery of $12,119.48 booked again as $11,840.18 of principal and $279.30 of interest |
| World Omni, World Omni Select, Hyundai, Mercedes-Benz, Capital One | Reversed payments are in the adjustment column | Taken off principal | Balances then add up |
| Volkswagen | Adjustments at payoff are losses | Counted as losses | 23,651,584 + 1,100,698 = 24,752,282 against 24,709,041 reported |
| California Republic | A recovery is shown again as principal | Counted once | Balances then add up |
| BMW | The adjustment column repeats the part of the principal that was paid early | Dropped | BMW 2018-A's report for February 2018: 30,672,998 of scheduled principal and 13,271,381 paid early, against 44,019,000 in the file's principal column alone |
| BMW | 386 loans of 2018-A go from a full balance to none with code 99 and no payment | Bought back at the balance | With the loans marked as bought back they come to 8.71 million. The reports show 8.89 million of purchase payments, interest included |
| BMW, Ally | A charged-off loan's balance clears with more than the loss: the car's sale came off first, or in a later month | What is missing counts as paid | The losses already match the reports without it (BMW 2018-A to the dollar, Ally 2017-1 within $300) |
| BMW | Principal runs a few dollars off the change in balance on most loans, and about 0.4% of the pool too high in month 1 | Principal is what the balance fell by | BMW 2024-A, June 2024: 143.0 million in the column, 134.9 million by balance, 134.9 million reported |
| Hyundai 2023-B and 2025-C | Loans are shown from the first of the month, and the cutoff came days later. Balances fall by 6.9 and 17.4 million with no payment shown | Taken off the opening balance | The pools then match the first reports |
| Mercedes-Benz | Sale proceeds are left out | Net loss is not checked, and recoveries come from the reports | Mercedes-Benz 2020-1: 9,367,411 reported, 4,859,546 in the file. Charge-offs match exactly |
| Exeter, 14 deals sold from 2023 on | Every loan opens at zero and its balance arrives as a negative adjustment in month 1 | The adjustment is the opening balance | The balances add up to the reported pool within 0.25% |

**Small write-offs.** Lenders write off a few dollars on many loans that pay off. In 26 test deals,
98.8% of 10,694 write-offs under $25 carry the code for a payoff, and 99.2% of 108,463 write-offs of
$1,000 or more carry the code for a charge-off. A charge-off here is $100 or more.

**Loans that come back.** When a written-off loan returns with a balance, its charge-off is taken back
in that month. A payoff that bounced is not the end of a loan: 8 to 79 loans a deal.

**Marks that did not stick.** Exeter 2021-1 marks 433 loans as bought back in its first month and shows
them as usual from the second. Drive 2020-1 files the whole balance of 198 loans, $6.1 million, as
adjustments in one month, and the loans carry on. A mark or adjustment that no balance followed is
dropped.

**Buybacks.** Drive's 2017 and 2018 deals bought back $40 to $99 million of loans each, and Santander
Drive's $27 to $59 million. A loan bought back counts as paid at its balance, which is the price the
deals' documents set.

## 5. Units

- Rates are decimals in most files and percents in BMW's.
- Payment-to-income is a percent in files from BMW, California Republic, Capital One and Nissan.
- The servicing fee is filed as 1.0 for 1% by BMW and California Republic, and as a monthly rate by
  CarMax and CarMax Select. For 37 deals the file disagrees with what the deal's reports charge, and the
  reports are used: every CarMax Select deal (1.0% in the file, 2.25% charged), every World Omni Select
  deal (1.0% and 1.25%), Carvana's deals up to 2022-P3 (0.6% to 4.5%, and 1.0% or 2.5%), three Exeter
  Select deals (3.0% and 2.0%), five Santander Drive deals from 2021 and 2022 (4.0% and 3.0%) and four
  Bridgecrest deals (3.5% or nothing, and 3.0%).
- A credit score of 0 means there is none: 19.3% of the Drive loans checked, 10.6% of Santander Drive,
  7.5% of Exeter, 6.9% of Bridgecrest, 6.3% of Carvana and 5.0% of CarMax Select. For Ford, 13.9% of
  scores fall outside 250 to 900, which is a commercial scale. All of these are "no score."
- Car values come from different sources: invoice, sticker price or a used-car guide. Loan-to-value is
  comparable within a lender and only roughly between lenders.

## 6. The lenders' reports

- **Santander Drive and Drive, loans bought back after they were charged off.** The printed running
  total of net losses takes off a line called "Other Adjustments" that the month's own net loss leaves
  out. It is what Santander paid the trust for loans it had already charged off: in all 1,651 months that
  have a figure there, it equals, to the cent, the principal paid on bought-back loans less the
  bought-back loans that were still in the pool. The loan files mark those loans with the
  buyback code after their charge-off and leave the price blank. In the four deals checked, the price
  runs 2% to 10% under what the loan file shows as still missing in most months, and up to 17% under in
  a few. The reports give no reason for the purchases. On deals sold before 2020 they come to 0.7% to 1.7% of the pool, and to under 0.1% since.
  The check on net loss uses the sum of the monthly figures. Returns leave the money out, because it
  came from the lender and not from the loan, and are shown with it as well.
- **Exeter** prints recoveries after costs and the loan file shows them before, so its net loss in the
  loan file runs 1.4% to 2.3% lower. **Carvana** prints the costs on their own line.
- **Ally** prints two balances. "Principal balance" is a discounted one in 2022-2, 2022-3 and 2023-1, and
  "Aggregate Amount Financed" is the full one. The full one is used.
- **Ford 2020-A's** first report covers April and May 2020 in two tables, so its closing balance comes from
  May and its losses are added up.
- **CarMax 2025-2** printed its first month's dates on its next two reports. A report that opens with the
  balance another one closed with belongs to the month after it.
- **Nissan 2018-C and 2019-A** have prospectuses for a larger pool cut a month before the one sold: 50,452
  loans and $1.196 billion against 48,987 and $1.146 billion, and 60,489 and $1.466 billion against 58,285
  and $1.394 billion. Their loans are compared with the first report.
- **Late loans** match too. In September 2023 the loans 61 to 90 days late in Santander Drive 2022-1's file
  come to $37,487,546.93, and its report prints the same figure. Fifth Third 2017-1's do in March 2019, at
  $1,279,449.05. The files' total for 60 days and more runs about 6% above the reports' total for more than
  60, because a loan exactly 60 days late counts in the first and not in the second.
- **Ford 2024-A's** column headed "Cumulative Net Loss" holds single months.
- **GM Financial** prints a net gain without a minus sign in some months.
- **Misprints.** Drive 2018-1 gives another deal's loan count for a year. Carvana 2022-P2 gives the
  wrong count from its second month on. BMW 2018-A has a mistyped balance.
- **Reports that could not be used.** Six of 19,076. Ford 2017-C and Honda 2023-2 each filed another deal's
  report once, Ford 2020-A's first filing is a lease trust's report, and three filings hold no numbers
  (Carvana 2021-P1, Drive 2021-1 and 2021-2). Every month still has a report, because each was filed again.
- **Corrections.** USAA 2017-1 filed eight corrected reports in August 2019, and Ally 2019-2 corrected
  June and July 2020 in December 2020. The last version of a month counts, and the day it was filed is
  the day it counts as public.

## 7. The published loss assumptions

A lender that keeps the bottom slice of a deal has to publish how it valued it. A lender that keeps a
slice of every class does not. In the deals here that leaves out Honda, Toyota, Capital One, Carvana,
Exeter Select, Fifth Third, USAA, California Republic and most Exeter deals, and Ally's prospectuses
give no number.

- **AmeriCredit** has published 11% for every deal.
- **CarMax** gives a share of the total for each year, counted from the closing date and not the cutoff.
- **Nissan** gives losses only up to the point where it expects to call the deal.
- **World Omni** gives a rate and the share of losses in each of four years.
- **Santander Drive, Drive, Ford, Bridgecrest, Mercedes-Benz** and early **Exeter** deals print a curve
  by month.

Every lender's sentence and timing table was checked by eye on at least one deal, 49 sentences and 14
tables in all.

## 8. What lenders leave out

The rules ask for the same fields from everyone, and most are filled in. These are the gaps that matter
here, as shares of each lender's loans over all of its deals.

| Field | Where it is missing |
|---|---|
| Credit score | Carvana 27.6%, Ford 15.5%, Drive 15.2%, Santander Drive 12.8%, CarMax Select 7.6%, Bridgecrest 5.7%, Exeter 4.2%, under 2.2% for the rest. Four Carvana deals sold in 2026 have no scores at all. |
| Payment against income | Ford 17.7%, Volkswagen 8.3%, Ally 5.9%, USAA 4.6%, under 2% for the rest |
| Value of the car | World Omni 0.2%, nobody else |

**Subsidized rates.** A carmaker's finance arm often lowers the rate to sell a car, so that rate says little
about risk. The share of loans without a subsidy is 7% at BMW, 8% at Nissan, 11% at Ford, 14% at
Volkswagen, 15% at Hyundai, 23% at GM Financial, 27% at Toyota and Honda, 36% at Mercedes-Benz, 49% at
World Omni, 61% at AmeriCredit and 63% at Ally. It is all or nearly all of them at the lenders that
are not tied to a carmaker. The returns use loans without a subsidy only.

**Loan against car value.** The middle loan is for 149% of the car's value at Bridgecrest, 126% at Exeter
Select and 115% at Exeter, against 83% at BMW and 91% at Capital One. The amounts include taxes, fees and
add-ons, and the values come from different guides.

## 9. The newest month

Lenders file a month's numbers from about the 10th of the next month to the end of it. On December 23, 2026
every open deal but one had reported October, and about seven in ten had reported November. World Omni,
Exeter, AmeriCredit and GM Financial file late in the month. So the share of loans that are late is taken from the
latest month that at least 95% of open deals have reported.

- **GM Financial and AmeriCredit** put up the loan file a week or more before the report. On December 23
  their loan files for November were public and the reports were not. A net loss is always the report's, so
  it stops at October for those 20 deals. Their age, their late loans and the start of their forecasts are
  October's as well.
- **Honda 2023-1** filed a last report in September 2026 with a pool of zero and no loan file. Its last
  loans are read from the month before.
- **World Omni 2022-C** last reported September 2026, with 9.3% of its pool left. A deal counts as ended
  when nothing has been filed for 75 days or its report shows a pool of zero.

## 10. LoanTape's delinquency rates

LoanTape (https://loantapedata.com, CC BY 4.0) publishes monthly delinquency rates from the same filings for
20 groups of lenders. They are used to check this project's rates and for nothing else.

This project counts a deal from its first month after the sale. Counted like that, its balances come to
92% of LoanTape's and its rates run a little higher: by 0.10 points on average for loans 60 or more days
late, and by up to 0.63 points for subprime loans 30 or more days late in 2017. LoanTape's totals fit a
count that also takes in the file each lender puts up at the sale. Hardly anyone in those files is late,
so they pull the rates down, most of all in 2017 when most deals were new. With those files counted in, the balances come to 99% of
LoanTape's and the average gap is 0.02 points at 60 days and 0.07 at 30.

## 11. The small files behind the weekly update

The weekly job runs on a GitHub machine that can't hold 15 GB of loan history, so it works from a few small
files in `live/`:

| File | What it holds |
|---|---|
| `table.json` | What share of a balance was later written off, by credit group, score band, days late and deal age, from the last full run |
| `state.csv` | Each open deal's balance in its newest month, by score band and days late. No group is smaller than 30 loans |
| `files.csv` | Each open deal's last 12 monthly files: loans, balance, 60 or more days late, and the file's SHA-256 |
| `starts.csv` | What the table expected a deal to lose, from every third month on. The deal's record against it scales its forecast |
| `forecasts.csv` | Every forecast, with the day it was made. Rows are added and never changed |
| `filings.csv` | Every filing looked at, and what became of it |

**One file read alone.** The full study follows each loan from month to month. The job only adds up the newest
file. For one month at every lender, the two ways put a different share of the balance in a group of score and
lateness by 0.31% at Carvana, 0.11% at BMW, 0.10% at Bridgecrest, 0.07% at Exeter Select, 0.05% at Exeter
and under 0.03% everywhere else. Newly charged-off loans can't be counted that way: the count would be off by
47% at Fifth Third and 18% at BMW. So "where the loans went" on the deal pages stays as of the last full run.

**Small groups.** A group under 30 loans is added to the next one, first by lateness and then by score. The
merged group takes the average of what its parts lose, weighted by the balances behind the table. Made both
ways on December 24, 2026, the 243 open deals' forecasts differ by 0.12 points at most and 0.006 on average.

**What it refuses.** No deal's balance has ever grown from one month to the next in 18,422 steps, and none has
lost more than 1.5% of the pool in a month. A filing that says otherwise is left out, with the reason in
`filings.csv`. So is a loan file whose balance is more than half a percent of the pool away from the report's,
one with scores for fewer than half of its loans, and anything the parser can't read.

**Tried on real filings.** On December 24, 2026, one open deal from each of 23 lenders was put back to where
it stood on November 10 and the job was run against the SEC. It read 80 filings in 37 seconds and left out
one, a Hyundai filing with no loan file in it. Every reported number came out the same as in the full study,
balances within 0.06% and forecasts within 0.004 points.
