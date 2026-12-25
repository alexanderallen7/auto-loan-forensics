# How and when each loan ended, from the monthly records as the lender filed them.
#
# Written from the words of docs/plan.md (section 5 and changes 4, 6, 19, 26, 30, 40 and 41), so that it can
# disagree with the Python version. Money is in cents. Month 1 is the deal's first month.

OPEN <- 0L; CHARGED_OFF <- 1L; PAID_OFF <- 2L; REMOVED <- 3L; UNEXPLAINED <- 4L
HUNDRED_DOLLARS <- 10000L

# The SEC's codes for why a balance is zero. A record can carry more than one, so each has a bit of its own.
CODE <- c(prepaid = 2L, sold = 4L, bought_back = 8L, charged_off = 16L, moved = 32L, not_given = 128L)

# `records` is one row per loan and month, in that order, with loans numbered from 0. `opening` is each loan's
# balance at the cutoff and `late` how many days late it was then. `months` is how many the deal has.
endings <- function(records, opening, late, months) {
  n <- length(opening)
  loan <- records$loan + 1L
  coded <- function(names) bitwAnd(records$zero_code, sum(CODE[names])) > 0L
  first_month <- function(rows) {
    rows <- which(rows)
    rows <- rows[!duplicated(loan[rows])]
    out <- rep(NA_integer_, n)
    out[loan[rows]] <- records$month[rows]
    out
  }
  last_row <- function(rows) {
    rows <- which(rows)
    rows <- rows[!duplicated(loan[rows], fromLast = TRUE)]
    out <- rep(NA_integer_, n)
    out[loan[rows]] <- rows
    out
  }

  # What each loan owed as the month began.
  begins <- !duplicated(loan)
  owed <- c(0L, records$balance[-length(records$balance)])
  owed[begins] <- opening[loan[begins]]
  owed <- pmax(owed, 0L)

  # Charged off: $100 or more written off in total, or the code on a loan that still owed $100 or more.
  written <- as.numeric(pmax(records$chargeoff, 0L))
  total <- cumsum(written)
  before_loan <- (total - written)[begins]
  total <- total - rep(before_loan, times = tabulate(loan, n)[loan[begins]])
  off <- first_month(total >= HUNDRED_DOLLARS | (coded("charged_off") & owed >= HUNDRED_DOLLARS))

  # A mark or a zero balance counts only once the loan has no balance for good.
  owing <- last_row(records$balance > 0L)
  owing_month <- ifelse(is.na(owing), 0L, records$month[owing])
  for_good <- records$month >= owing_month[loan]

  # Bought back, sold or moved. Or the balance went to zero with no code and no loss, and at least half of it
  # and at least $100 left with no payment to show. What a loan owed before it was first listed was paid.
  not_shown <- owed - records$principal - records$chargeoff - records$repurchase
  not_shown[begins & records$month > 1L] <- 0
  silent <- owed >= HUNDRED_DOLLARS & not_shown >= HUNDRED_DOLLARS & 2 * not_shown >= owed & records$balance <= 0L &
    records$chargeoff <= 0L & bitwAnd(records$zero_code, bitwNot(CODE[["not_given"]])) == 0L
  taken <- first_month(for_good & (coded(c("sold", "bought_back", "moved")) | silent))
  paid <- first_month(for_good & (records$balance <= 0L | coded("prepaid")))

  # Dropped out of the file: paid off in the first month it is missing, unless it was last seen 60 or more
  # days late. A loan in no monthly file was last seen at the cutoff.
  final <- last_row(rep(TRUE, length(loan)))
  last <- ifelse(is.na(final), 0L, records$month[final])
  very_late <- ifelse(is.na(final), late, records$days_late[final]) >= 60L

  ending <- rep(OPEN, n)
  month <- rep(as.integer(months), n)
  gone <- last < months
  ending[gone] <- ifelse(very_late[gone], UNEXPLAINED, PAID_OFF)
  month[gone] <- ifelse(very_late[gone], last[gone], last[gone] + 1L)
  set <- function(when, what) {
    at <- !is.na(when)
    ending[at] <<- what
    month[at] <<- when[at]
  }
  set(paid, PAID_OFF)
  set(taken, REMOVED)
  called <- !is.na(taken) & taken == months                  # a called deal takes every loan out in its last month
  ending[called] <- OPEN
  set(off, CHARGED_OFF)
  list(ending = ending, month = month)
}

# Months from the cutoff to the end, or to the last time the loan was seen open. The deal's first period can
# cover more than one month. A loan taken out was last seen open at the end of the month before.
age_at <- function(end, first_months) {
  seen_to <- end$month - (end$ending == REMOVED)
  ifelse(seen_to > 0L, seen_to - 1L + as.integer(first_months), 0L)
}
