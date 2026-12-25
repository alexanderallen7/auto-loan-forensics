# The scorecard, fitted again at each date on what was public before it, and scored on the deals sold in the
# six months after. The bins, their directions and the rules are the ones in docs/plan.md (section 8 and
# change 14). The code is separate from the Python version.
#
#   Rscript validation/scorecard.R <folder with the files python -m alf rcheck wrote> <date> [<date> ...]

local({
  folder <- dirname(normalizePath(sub("^--file=", "", grep("^--file=", commandArgs(FALSE), value = TRUE)[1])))
  for (name in c("columns.R", "hazard.R")) source(file.path(folder, name))
})
library(survival)

given <- commandArgs(TRUE)
folder <- given[1]
days <- given[-1]
PERIOD <- 3L                                                 # months
STATE_GROUPS <- 5L
THIN <- 200                                                  # loan-periods of the average added to every state
HORIZONS <- c(24L, 36L)
ENOUGH <- 10L                                                # of each outcome, for a deal to have an AUC of its own

inputs <- read.csv(file.path(folder, "inputs.csv"), colClasses = c(edges = "character"))
four_bytes <- function(x) readBin(writeBin(as.numeric(x), raw(), size = 4L), "numeric", length(x), size = 4L)
edges <- lapply(strsplit(inputs$edges, ";"), four_bytes)     # the inputs arrive in four bytes, and 0.06 has to equal 0.06
names(edges) <- inputs$input
deals <- read.csv(file.path(folder, "sample.csv"))
public <- read.csv(file.path(folder, "public.csv"))
tests <- read.csv(file.path(folder, "tests.csv"))
loans <- read_columns(file.path(folder, "sample.whole.bin"), c("deal", "event", "age"), sum(deals$loans))
from_sample <- function(name) read_columns(file.path(folder, paste0("sample.", name, ".bin")), name, sum(deals$loans), "numeric")[[1]]

# Which bin each value falls in, counted from 1. The last bin of an input is for a missing value.
cut_up <- function(value_of, state_group, loans) {
  out <- vapply(seq_len(nrow(inputs)), function(j) {
    value <- value_of(inputs$input[j])
    bin <- switch(inputs$kind[j],
                  bins = findInterval(value, edges[[j]]) + 1L,
                  state = state_group[value + 1],
                  lender = as.integer(value) + 1L)
    ifelse(is.na(value), inputs$count[j], bin)
  }, integer(loans))
  matrix(out, ncol = nrow(inputs))
}

# States in five groups of about equal size by how often their loans were charged off.
group_states <- function(state, periods, off, states) {
  known <- !is.na(state)
  add <- function(x) { out <- numeric(states); s <- rowsum(as.numeric(x[known]), state[known] + 1); out[as.integer(rownames(s))] <- s; out }
  seen <- add(periods)
  bad <- add(off)
  rate <- (bad + THIN * sum(bad) / sum(seen)) / (seen + THIN)
  order <- order(rate)
  middle <- (cumsum(seen[order]) - seen[order] / 2) / sum(seen)
  out <- integer(states)
  out[order] <- as.integer(pmin(floor(middle * STATE_GROUPS), STATE_GROUPS - 1L)) + 1L
  out
}

for (day in days) {
  began <- Sys.time()
  # A deal's age in the last loan file that was public before the day.
  out <- public[public$filed < day & public$sold < day, ]
  known <- integer(nrow(deals))
  if (nrow(out)) { newest <- tapply(out$age, out$deal, max); known[as.integer(names(newest)) + 1L] <- newest }
  known <- known[loans$deal + 1L]
  whole <- known %/% PERIOD
  ended <- loans$event > 0L & loans$age <= whole * PERIOD
  periods <- ifelse(ended, as.integer(ceiling(loans$age / PERIOD)), pmin(loans$age, known) %/% PERIOD)
  use <- which(periods > 0L)
  periods <- periods[use]
  off <- ended[use] & loans$event[use] == 1L
  paid <- ended[use] & loans$event[use] == 2L
  value_of <- function(name) from_sample(name)[use]

  state_group <- if ("state" %in% inputs$kind) group_states(value_of("state"), periods, off, inputs$values[inputs$kind == "state"]) else NULL
  bins <- cut_up(value_of, state_group, length(use))
  first <- c(0L, cumsum(inputs$count)[-nrow(inputs)])        # the weights before an input's own
  size <- sum(inputs$count)
  plain <- sweep(bins, 2L, first, "+")
  storage.mode(plain) <- "integer"
  rm(bins)
  seen <- numeric(size)
  for (j in seq_len(ncol(plain))) { s <- rowsum(as.numeric(periods), plain[, j]); seen[as.integer(rownames(s))] <- s }

  # Charge-offs: fit, join bins that run the wrong way, and fit again until none do.
  level <- seq_len(size)
  fit <- NULL
  repeat {
    fit <- fit_hazard(matrix(level[plain], nrow(plain)), size, periods, off, start = fit)
    before <- level
    for (j in which(inputs$direction != 0)) {
      at <- first[j] + seq_len(inputs$count[j] - 1L)         # the bin for missing values stands apart
      at <- at[seen[at] > 0]
      level[at] <- ave(level[at], joined_bins(fit$bin[level[at]], seen[at], inputs$direction[j]), FUN = min)     # bins once joined stay joined
    }
    if (identical(level, before)) break
  }
  payoff <- fit_hazard(plain, size, periods, paid)
  weight <- list(off = fit$bin[level], paid = payoff$bin)

  # A lender with no history gets the average of the lenders that have one.
  for (j in which(inputs$kind == "lender")) {
    at <- first[j] + seq_len(inputs$count[j])
    new <- at[seen[at] == 0]
    old <- at[seen[at] > 0]
    for (k in names(weight)) weight[[k]][new] <- weighted.mean(weight[[k]][old], seen[old])
  }
  write.csv(data.frame(input = rep(inputs$input, inputs$count), bin = sequence(inputs$count) - 1L, loans = tabulate(plain, size), loan_periods = seen, joined = level,
                       off = weight$off, paid = weight$paid),
            file.path(folder, paste0("effects_", day, ".csv")), row.names = FALSE)
  write.csv(data.frame(period = seq_along(fit$period), off = fit$period, paid = payoff$period), file.path(folder, paste0("periods_", day, ".csv")), row.names = FALSE)
  fitted <- Sys.time()

  mine <- tests[tests$day == day, ]
  scores <- lapply(seq_len(nrow(mine)), function(i) {
    d <- mine[i, ]
    what <- read_columns(file.path(folder, paste0(d$deal, ".whole.bin")), c("event", "age", "fresh"), d$loans)
    told <- read_columns(file.path(folder, paste0(d$deal, ".inputs.bin")), inputs$input, d$loans, "numeric")
    at <- sweep(cut_up(function(name) told[[name]], state_group, d$loans), 2L, first, "+")
    chance <- function(period, weight) {
      ahead <- period[pmin(seq_len(max(HORIZONS) / PERIOD), length(period))]      # periods past the data keep the last weight
      plogis(outer(rowSums(matrix(weight[at], nrow(at))), ahead, "+"))
    }
    by <- charged_off_by(chance(fit$period, weight$off), chance(payoff$period, weight$paid))
    writeBin(by[, 12], file.path(folder, paste0(d$deal, ".risk.bin")), size = 4L)
    writeBin(by[, 8], file.path(folder, paste0(d$deal, ".risk24.bin")), size = 4L)
    do.call(rbind, lapply(HORIZONS[HORIZONS <= d$age], function(h) {
      done <- what$event > 0L & what$age <= h
      count <- (done | what$age >= h) & what$fresh == 1L       # a loan that left before then is not a good loan
      bad <- as.integer(done & what$event == 1L)[count]
      p <- pmin(pmax(by[count, h / PERIOD], 1e-6), 1 - 1e-6)
      enough <- min(sum(bad), sum(1L - bad)) >= ENOUGH
      data.frame(deal = d$deal, horizon = h, loans = length(bad), bad = sum(bad), auc = if (enough) concordance(bad ~ p)$concordance else NA,
                 log_loss = -sum(ifelse(bad == 1L, log(p), log1p(-p))), brier = sum((p - bad)^2), expected = sum(p))
    }))
  })
  if (length(scores)) write.csv(do.call(rbind, scores), file.path(folder, paste0("scores_", day, ".csv")), row.names = FALSE)
  cat(sprintf("%s: %d loans, %d charge-offs, fitted in %.0f s, %d deals scored in %.0f s\n", day, length(use), sum(off),
              as.numeric(difftime(fitted, began, units = "secs")), nrow(mine), as.numeric(difftime(Sys.time(), fitted, units = "secs"))))
}
