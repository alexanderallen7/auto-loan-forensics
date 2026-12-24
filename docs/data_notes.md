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

Nothing raw is kept. Each file's SHA-256 is recorded and its contents go straight into Parquet.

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
- **Which files are months of the deal.** The cutoff date decides, and not the filing date. Ford 2020-A
  filed its first month before the sale. Mercedes-Benz 2020-1 did too, and then filed one file for two
  months. Ally 2019-1 filed the state at the cutoff again after the sale. Drive 2017-3 labels its launch
  file with the whole of September 2017 although its cutoff was September 10. Its closing balance is
  the one in the prospectus, so it is read as the pool and not as a month.

## 3. Loan numbers

- **BMW** changed its loan numbers in December 2023. Loans are matched by facts that never change:
  amount, dates, term, car value, model year and score.
- **Exeter** hides part of each number, and different loans can end up with the same one. In Exeter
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
  CarMax and CarMax Select. In two places the file disagrees with what the deal's reports charge, and
  the reports are used: Carvana 2020-P1 (4.5% in the file, 1.0% charged) and World Omni Select (1.0%
  and 1.25%).
- A credit score of 0 means there is none: 19.3% of the Drive loans checked, 10.6% of Santander Drive,
  7.5% of Exeter, 6.9% of Bridgecrest, 6.3% of Carvana and 5.0% of CarMax Select. For Ford, 13.9% of
  scores fall outside 250 to 900, which is a commercial scale. All of these are "no score."
- Car values come from different sources: invoice, sticker price or a used-car guide. Loan-to-value is
  comparable within a lender and only roughly between lenders.

## 6. The lenders' reports

- **Santander Drive and Drive, loans bought back after they were charged off.** The printed running
  total of net losses takes off a line called "Other Adjustments" that the month's own net loss leaves
  out. It is what Santander paid the trust for loans it had already charged off: in 1,606 of the 1,612
  months that have a figure there, it equals, to the dollar, the principal paid on bought-back loans
  less the bought-back loans that were still in the pool. The loan files mark those loans with the
  buyback code after their charge-off and leave the price blank. In the four deals checked, the price
  runs 2% to 10% under what the loan file shows as still missing in most months, and up to 17% under in
  a few. The reports give no reason for the purchases. On deals sold before 2020 they come to 0.7% to 1.7% of the pool, and to under 0.1% since.
  The check on net loss uses the sum of the monthly figures. Returns leave the money out, because it
  came from the lender and not from the loan, and are shown with it as well.
- **Exeter** prints recoveries after costs and the loan file shows them before, so its net loss in the
  loan file runs 1.4% to 2.3% lower. **Carvana** prints the costs on their own line.
- **Ford 2024-A's** column headed "Cumulative Net Loss" holds single months.
- **GM Financial** prints a net gain without a minus sign in some months.
- **Misprints.** Drive 2018-1 gives another deal's loan count for a year. Carvana 2022-P2 gives the
  wrong count from its second month on. BMW 2018-A has a mistyped balance.
- **Wrong attachments.** Ford 2017-C has one filing with 2017-B's report in it. Ford 2020-A's first
  filing is a lease trust's report.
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
