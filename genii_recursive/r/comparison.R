# Comparative experiment: every system against the single pass, on the same problems.

compare_systems <- function(runs) {
  right <- wide(runs, "right")
  others <- setdiff(colnames(right), "single")
  base <- right[, "single"]
  rows <- lapply(others, function(s) {
    x <- right[, s]
    better <- sum(x == 1 & base == 0)
    worse <- sum(x == 0 & base == 1)
    range <- bootstrap(cbind(x, base), function(m) mean(m[, 1] - m[, 2]))
    # The share of discordant problems that the system wins has a Beta posterior under a flat prior.
    chance <- 1 - pbeta(0.5, better + 1, worse + 1)
    data.frame(system = s, difference = mean(x - base), low = range[1], high = range[2], better = better, worse = worse,
               p = if (better + worse) binom.test(better, better + worse)$p.value else 1, chance = chance)
  })
  result <- do.call(rbind, rows)
  # Several systems are tested at once, so the p values are corrected.
  result$p_corrected <- p.adjust(result$p, "holm")
  result
}

# An interval of a share that stays sensible with few problems, and near 0 and 1.
wilson <- function(k, n) as.vector(prop.test(k, n, correct = FALSE)$conf.int)

# Accuracy by domain, and for kinds of problems that did or did not occur in training.
accuracy_by_group <- function(runs) {
  systems <- intersect(names(NAMES), unique(runs$system))
  domains <- sort(unique(runs$domain))
  cells <- sapply(systems, function(s) {
    mine <- runs[runs$system == s, ]
    share <- function(rows) if (any(rows)) paste0(percent(mean(mine$right[rows])), " of ", sum(rows)) else "-"
    c(sapply(domains, function(d) share(mine$domain == d)), `Kinds seen in training` = share(mine$held_out == 0),
      `New kinds` = share(mine$held_out == 1))
  })
  data.frame(System = NAMES[systems], t(cells), check.names = FALSE)
}

accuracy_of <- function(runs) {
  right <- wide(runs, "right")
  tokens <- wide(runs, "tokens")
  do.call(rbind, lapply(colnames(right), function(s) {
    n <- nrow(right)
    k <- sum(right[, s])
    range <- wilson(k, n)
    data.frame(system = s, problems = n, right = k, accuracy = k / n, low = range[1], high = range[2], tokens = mean(tokens[, s]))
  }))
}

# How many problems a difference of this size needs, to be found with 80% power by McNemar's test.
problems_needed <- function(better, worse, n) {
  p <- (better + 0.5) / (n + 1)
  q <- (worse + 0.5) / (n + 1)
  if (abs(p - q) < 1e-9) return(NA)
  d <- p + q
  ceiling((qnorm(0.975) * sqrt(d) + qnorm(0.8) * sqrt(d - (p - q)^2))^2 / (p - q)^2)
}

draw_accuracy <- function(table) function() {
  n <- nrow(table)
  par(mar = c(3.2, 7.5, 3.4, 3))
  y <- rev(seq_len(n))
  plot(NA, xlim = c(0, 1), ylim = c(0.5, n + 0.5), axes = FALSE, xlab = "", ylab = "", xaxs = "i")
  abline(v = seq(0, 1, 0.25), col = INK["grid"], lwd = 1)
  axis(1, seq(0, 1, 0.25), percent(seq(0, 1, 0.25)), lwd = 0)
  segments(table$low, y, table$high, y, col = SERIES[1], lwd = 2, lend = 1)
  points(table$accuracy, y, pch = 21, bg = SERIES[1], col = INK["surface"], cex = 1.7, lwd = 2)
  text(table$accuracy, y + 0.32, percent(table$accuracy), col = INK["text"], cex = 0.85)
  mtext(NAMES[table$system], side = 2, at = y, line = 0.6, col = INK["text"], cex = 0.85)
  title_of("Problems solved correctly", paste0(table$problems[1], " problems, the same for all; lines are 95% intervals"))
}

draw_cost <- function(table) function() {
  par(mar = c(3.6, 3.6, 3.4, 1.5))
  top <- max(table$tokens) * 1.22
  plot(NA, xlim = c(0, top), ylim = c(0, 1), axes = FALSE, xlab = "tokens for each problem", ylab = "", yaxs = "i", xaxs = "i")
  abline(h = seq(0, 1, 0.25), col = INK["grid"], lwd = 1)
  ticks <- pretty(c(0, top), 5)
  axis(1, ticks, formatC(ticks, format = "d", big.mark = ","), lwd = 0)
  axis(2, seq(0, 1, 0.25), percent(seq(0, 1, 0.25)), lwd = 0)
  points(table$tokens, table$accuracy, pch = 21, bg = SERIES[1], col = INK["surface"], cex = 1.9, lwd = 2, xpd = NA)
  # Labels to the right, moved apart where points are close.
  o <- order(table$accuracy)
  place <- table$accuracy[o]
  for (i in seq_along(place)[-1]) place[i] <- max(place[i], place[i - 1] + 0.055)
  # A little of the background behind each name, so that no line runs through it.
  wide <- strwidth(NAMES[table$system[o]], cex = 0.85)
  rect(table$tokens[o] + top * 0.014, place - 0.022, table$tokens[o] + top * 0.022 + wide, place + 0.022, col = INK["surface"], border = NA)
  text(table$tokens[o] + top * 0.018, place, NAMES[table$system[o]], adj = 0, col = INK["text"], cex = 0.85, xpd = NA)
  title_of("What the accuracy costs", "share of problems solved, against the computation used")
}
