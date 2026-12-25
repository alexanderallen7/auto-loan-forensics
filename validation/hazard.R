# The chance that a loan still open is charged off, or pays off, in each three-month period: a logistic
# model with one weight for each period and one for each bin of each input, fitted by Newton's method on
# sparse matrices. With no pull it finds what glm() finds, which tests/test_rcheck.py checks.

suppressPackageStartupMessages(library(Matrix))

# `column` says, for each loan and input, which weight its bin has. A loan was watched for `periods`, and
# `event` says whether the last of them ended in one. `pull` draws every bin's weight toward zero, as if
# by a prior with that precision, which also settles bins no loan can tell apart.
fit_hazard <- function(column, size, periods, event, pull = 1, start = NULL, block = 200000L) {
  horizon <- max(periods)
  inputs <- ncol(column)
  blocks <- lapply(split(seq_along(periods), (seq_along(periods) - 1L) %/% block), function(rows)
    list(at = as.integer(t(column[rows, , drop = FALSE]) - 1L), periods = periods[rows], event = event[rows]))
  rm(column)
  sparse <- function(b, x) {                                 # a column for each loan, a row for each weight
    loans <- length(b$periods)
    new("dgCMatrix", i = b$at, p = seq.int(0L, by = inputs, length.out = loans + 1L), Dim = c(as.integer(size), loans), x = rep(x, each = inputs, length.out = inputs * loans))
  }
  hits <- tabulate(periods[event], horizon)
  watched <- rev(cumsum(rev(tabulate(periods, horizon))))

  add_up <- function(period, bin, slopes = TRUE) {
    total <- 0
    slope <- numeric(horizon + size)
    curve <- matrix(0, horizon + size, horizon + size)
    P <- seq_len(horizon)
    B <- horizon + seq_len(size)
    for (b in blocks) {
      bins <- sparse(b, 1)
      own <- as.vector(crossprod(bins, bin))
      line <- outer(own, period, "+")
      live <- outer(b$periods, P, ">=")
      chance <- plogis(line) * live
      ended <- cbind(which(b$event), b$periods[b$event])
      total <- total + sum(line[ended]) + sum(plogis(line[live], lower.tail = FALSE, log.p = TRUE))
      if (!slopes) next
      spread <- chance * (1 - chance)
      slope[P] <- slope[P] - colSums(chance)
      slope[B] <- slope[B] + as.vector(bins %*% (b$event - rowSums(chance)))
      curve[cbind(P, P)] <- curve[cbind(P, P)] + colSums(spread)
      across <- as.matrix(bins %*% spread)
      curve[B, P] <- curve[B, P] + across
      curve[P, B] <- curve[P, B] + t(across)
      curve[B, B] <- curve[B, B] + as.matrix(tcrossprod(sparse(b, sqrt(rowSums(spread)))))
    }
    slope[P] <- slope[P] + hits
    list(total = total - pull / 2 * sum(bin^2), slope = slope - c(numeric(horizon), pull * bin), curve = curve + diag(rep(c(0, pull), c(horizon, size))))
  }

  if (is.null(start)) start <- list(period = qlogis(hits / watched), bin = numeric(size))
  at <- c(start$period, start$bin)
  period <- function(x) x[seq_len(horizon)]
  bin <- function(x) x[horizon + seq_len(size)]
  now <- add_up(period(at), bin(at))
  for (turn in 1:50) {
    step <- solve(now$curve, now$slope)
    share <- 1
    while (add_up(period(at + share * step), bin(at + share * step), FALSE)$total < now$total - 1e-6 && share > 1e-4) share <- share / 2
    at <- at + share * step
    if (max(abs(share * step)) < 1e-7) break
    now <- add_up(period(at), bin(at))
  }
  list(period = period(at), bin = bin(at), turns = turn)
}

# Neighboring bins whose weights run against the direction set in advance share one weight: the average of
# the two, weighted by how many loan-periods each has. Returns which bins belong together.
joined_bins <- function(weight, seen, direction) {
  groups <- list()
  for (k in seq_along(weight)) {
    groups[[length(groups) + 1L]] <- list(value = weight[k] * direction, seen = seen[k], members = k)
    while (length(groups) > 1L && groups[[length(groups) - 1L]]$value > groups[[length(groups)]]$value + 1e-9) {
      a <- groups[[length(groups) - 1L]]
      b <- groups[[length(groups)]]
      groups <- groups[-length(groups)]
      groups[[length(groups)]] <- list(value = (a$value * a$seen + b$value * b$seen) / (a$seen + b$seen), seen = a$seen + b$seen, members = c(a$members, b$members))
    }
  }
  out <- integer(length(weight))
  for (g in seq_along(groups)) out[groups[[g]]$members] <- g
  out
}

# The chance that a loan has been charged off by the end of each period, when it can also pay off first.
charged_off_by <- function(off, paid) {
  out <- matrix(0, nrow(off), ncol(off))
  open <- rep(1, nrow(off))
  gone <- rep(0, nrow(off))
  for (t in seq_len(ncol(off))) {
    gone <- gone + open * off[, t]
    open <- open * (1 - off[, t] - paid[, t])
    out[, t] <- gone
  }
  out
}
