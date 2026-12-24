import datetime as dt

import pytest

from alf.ingest import prospectus as P

SOLD = dt.date(2022, 2, 10)


@pytest.mark.parametrize("line, last_day", [
    ("Cutoff Date means the close of business on December 31, 2021.", "2021-12-31"),
    ("the trust property is based on the pool as of the cutoff date, which is January 23, 2022.", "2022-01-23"),
    ("The cutoff date for the receivables is the opening of business on January 1, 2022.", "2021-12-31"),
    ("The trust will purchase the receivables as of January 1, 2022, or the cutoff date.", "2021-12-31"),
    ("Cutoff Date\nThe close of business on January 5, 2022.", "2022-01-05")])
def test_the_cutoff_is_the_last_day_the_lender_keeps(line, last_day):
    assert P.cutoff(line, SOLD)[0].isoformat() == last_day


def test_dates_of_earlier_deals_and_other_periods_are_not_the_cutoff():
    text = "\n".join(["Cut-off Date | December 26, 2009 | February 26, 2011",
                      "had received a payment extension since the cutoff date and through January 28, 2022",
                      "as of a cutoff date of January 1, 2022 and monies received after it",
                      "Cutoff date means January 1, 2022."])
    assert P.cutoff(text, SOLD)[0] == dt.date(2021, 12, 31)
    assert P.cutoff("no date here", SOLD) is None


def test_the_pool_and_not_the_lenders_whole_book():
    text = "\n".join(["Number of Receivables Originated | 74,427 | 145,209 | 206,614", "Number of Receivables | 235,862 | 206,614 | 145,209 | 163,763 | 185,719",
                      "Number of Receivables | 80,027", "Aggregate Original Principal Balance | 1,725,476,005 | 3,384,690,186",
                      "Aggregate Outstanding Principal Balance | $1,433,531,134.87"])
    assert P.loans(text) == 80027 and P.balance(text) == 1433531134.87


def test_a_split_pool_is_read_as_its_total():
    assert P.loans("Number of Automobile Loan Contracts | 6,120 | 35,139 | 41,259") == 41259
    assert P.loans("Number of Receivables | 20,843 | 5,331 | 15,512") == 20843
