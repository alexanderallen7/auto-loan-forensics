# One lender's survival curves: of every 100 loans, how many had been charged off, paid off or were still
# open at each age. Charge-offs and payoffs compete, so these are the Aalen-Johansen curves of R's survival
# package and not one Kaplan-Meier curve for each.
#
#   Rscript validation/survival.R <folder with the files python -m alf rcheck wrote>

library(survival)
this <- sub("^--file=", "", grep("^--file=", commandArgs(FALSE), value = TRUE)[1])
source(file.path(dirname(this), "columns.R"))
source(file.path(here(), "endings.R"))

folder <- commandArgs(TRUE)[1]
deals <- read.csv(file.path(folder, "deals.csv"))
MONTHS <- c("loan", "month", "balance", "principal", "chargeoff", "repurchase", "days_late", "zero_code")
LOANS <- c("opening", "late", "score")
EDGES <- c(-Inf, 500, 540, 580, 620, 660, 700, 740, 780)
BANDS <- c("under 500", "500 to 539", "540 to 579", "580 to 619", "620 to 659", "660 to 699", "700 to 739", "740 to 779", "780 and up", "no score")

all <- lapply(seq_len(nrow(deals)), function(i) {
  d <- deals[i, ]
  loans <- read_columns(file.path(folder, paste0(d$deal, ".loans.bin")), LOANS, d$loans)
  records <- read_columns(file.path(folder, paste0(d$deal, ".months.bin")), MONTHS, d$records)
  end <- endings(records, loans$opening, loans$late, d$months)
  event <- ifelse(end$ending == CHARGED_OFF, 1L, ifelse(end$ending == PAID_OFF, 2L, 0L))
  age <- age_at(end, d$first_months)
  write_columns(file.path(folder, paste0(d$deal, ".endings.bin")), list(end$ending, end$month, event, age))
  scored <- loans$score >= 250L & loans$score <= 900L
  band <- ifelse(scored, findInterval(loans$score, EDGES), length(BANDS))
  keep <- loans$opening > 0L                                  # a loan with no balance at the cutoff was never at risk
  data.frame(event = event[keep], age = age[keep], band = band[keep])
})
all <- do.call(rbind, all)

curve <- function(loans, group) {
  loans <- loans[loans$age > 0L, ]                            # never seen after the cutoff
  what <- factor(loans$event, 0:2, c("open", "charged off", "paid off"))
  fit <- survfit(Surv(loans$age, what) ~ 1)
  at <- summary(fit, times = seq_len(max(loans$age)), extend = TRUE)
  share <- at$pstate
  colnames(share) <- fit$states
  at_risk <- rev(cumsum(rev(tabulate(loans$age, max(loans$age)))))
  data.frame(group = group, age = seq_len(max(loans$age)), at_risk = at_risk,
             charged_off = share[, "charged off"], paid_off = share[, "paid off"], open = share[, "(s0)"])
}

curves <- list(curve(all, "all"))
for (b in sort(unique(all$band))) curves[[length(curves) + 1L]] <- curve(all[all$band == b, ], BANDS[b])
write.csv(format(do.call(rbind, curves), digits = 15, trim = TRUE), file.path(folder, "curves.csv"), row.names = FALSE, quote = 1)
cat(sprintf("%d deals, %d loans\n", nrow(deals), nrow(all)))
