# What each further cycle adds, and what it costs.

# The answer after cycle t. A system that stopped earlier keeps the answer it had.
after_cycle <- function(cycles, system, value) {
  mine <- cycles[cycles$system == system, ]
  tasks <- unique(mine$task)
  last <- max(mine$index)
  sapply(0:last, function(t) {
    sapply(tasks, function(task) {
      rows <- mine[mine$task == task & mine$index <= t, ]
      rows[which.max(rows$index), value]
    })
  })
}

marginal_gain <- function(cycles) {
  systems <- intersect(c("multi_pass", "recursive", "full"), unique(cycles$system))
  do.call(rbind, lapply(systems, function(s) {
    right <- as.matrix(after_cycle(cycles, s, "right"))
    tokens <- as.matrix(after_cycle(cycles, s, "tokens"))
    if (ncol(right) < 2) return(NULL)
    do.call(rbind, lapply(2:ncol(right), function(t) {
      change <- right[, t] - right[, t - 1]
      range <- bootstrap(change, function(m) mean(m[, 1]))
      extra <- mean(tokens[, t] - tokens[, t - 1])
      data.frame(system = s, cycle = t - 1, before = mean(right[, t - 1]), after = mean(right[, t]), gain = mean(change),
                 low = range[1], high = range[2], repaired = sum(change == 1), broken = sum(change == -1), extra_tokens = extra)
    }))
  }))
}

draw_cycles <- function(cycles) function() {
  systems <- intersect(c("multi_pass", "recursive", "full"), unique(cycles$system))
  lines <- lapply(systems, function(s) colMeans(as.matrix(after_cycle(cycles, s, "right"))))
  last <- max(lengths(lines)) - 1
  par(mar = c(3.6, 3.6, 3.4, 8))
  plot(NA, xlim = c(0, last), ylim = c(0, 1), axes = FALSE, xlab = "cycles after the first attempt", ylab = "", yaxs = "i")
  abline(h = seq(0, 1, 0.25), col = INK["grid"], lwd = 1)
  axis(1, 0:last, lwd = 0)
  axis(2, seq(0, 1, 0.25), percent(seq(0, 1, 0.25)), lwd = 0)
  ends <- sapply(lines, tail, 1)
  for (i in seq_along(lines)) {
    x <- seq_along(lines[[i]]) - 1
    lines(x, lines[[i]], col = SERIES[i], lwd = 2.6, lend = 1, ljoin = 1)
    points(x, lines[[i]], pch = 21, bg = SERIES[i], col = INK["surface"], cex = 1.6, lwd = 2, xpd = NA)
  }
  o <- order(ends)
  place <- ends[o]
  for (i in seq_along(place)[-1]) place[i] <- max(place[i], place[i - 1] + 0.07)
  segments(last + 0.04 * last, ends[o], last + 0.09 * last, place, col = SERIES[o], lwd = 1.5, xpd = NA)
  text(last + 0.11 * last, place, paste(NAMES[systems[o]], percent(ends[o])), adj = 0, col = INK["text"], cex = 0.85, xpd = NA)
  title_of("Problems solved, by number of cycles allowed", "a system that stopped earlier keeps its answer")
}

# What the rewriting does by itself, and what the decision to keep or refuse a rewrite adds.
rewriting <- function(changes) {
  systems <- intersect(c("multi_pass", "recursive", "full"), unique(changes$system))
  do.call(rbind, lapply(systems, function(s) {
    mine <- changes[changes$system == s, ]
    wrong <- mine[mine$right_before == 0, ]
    right <- mine[mine$right_before == 1, ]
    data.frame(system = s, rewrites = nrow(mine), wrong_before = nrow(wrong), repaired = sum(wrong$right_after),
               repaired_kept = sum(wrong$right_after & wrong$accepted), right_before = nrow(right), broken = sum(!right$right_after),
               broken_kept = sum(!right$right_after & right$accepted))
  }))
}
