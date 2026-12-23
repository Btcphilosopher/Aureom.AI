# Bayesian calibration: does a confidence of 80% mean right in 80% of the cases?
#
# Cox's model: logit P(right) = a + b * logit(confidence). Perfect calibration is a = 0, b = 1. A slope below 1 means the
# confidence is more extreme than the evidence allows. The posterior is drawn by a Metropolis sampler.

logit <- function(p) log(p / (1 - p))

recalibrate <- function(confidence, right, draws = 6000, warmup = 2000) {
  x <- logit(pmin(pmax(confidence, 0.01), 0.99))
  # Priors centred on perfect calibration.
  log_posterior <- function(w) {
    eta <- w[1] + w[2] * x
    sum(right * eta - log1p(exp(eta))) + dnorm(w[1], 0, 1, log = TRUE) + dnorm(w[2], 1, 0.5, log = TRUE)
  }
  start <- optim(c(0, 1), function(w) -log_posterior(w), hessian = TRUE)
  # Steps shaped like the posterior itself, scaled for two dimensions.
  step <- t(chol(solve(start$hessian))) * 2.38 / sqrt(2)
  chain <- matrix(NA_real_, draws, 2)
  w <- start$par
  now <- log_posterior(w)
  accepted <- 0
  for (i in seq_len(draws + warmup)) {
    proposal <- w + as.vector(step %*% rnorm(2))
    then <- log_posterior(proposal)
    if (log(runif(1)) < then - now) {
      w <- proposal
      now <- then
      accepted <- accepted + (i > warmup)
    }
    if (i > warmup) chain[i - warmup, ] <- w
  }
  list(chain = chain, acceptance = accepted / draws)
}

calibration_table <- function(runs) {
  systems <- intersect(names(NAMES), unique(runs$system))
  do.call(rbind, lapply(systems, function(s) {
    mine <- runs[runs$system == s & !is.na(runs$confidence), ]
    if (nrow(mine) < 8 || length(unique(mine$right)) < 2) return(NULL)
    fit <- recalibrate(mine$confidence, mine$right)
    gap <- bootstrap(cbind(mine$confidence, mine$right), function(m) mean(m[, 1]) - mean(m[, 2]))
    slope <- quantile(fit$chain[, 2], c(0.5, 0.025, 0.975), names = FALSE)
    # Whether confidence at least puts right answers above wrong ones: the chance that it does for a random pair.
    r <- rank(mine$confidence)
    k <- sum(mine$right)
    order <- (sum(r[mine$right == 1]) - k * (k + 1) / 2) / (k * (nrow(mine) - k))
    data.frame(system = s, confidence = mean(mine$confidence), accuracy = mean(mine$right), gap = mean(mine$confidence) - mean(mine$right),
               gap_low = gap[1], gap_high = gap[2], brier = mean((mine$confidence - mine$right)^2), ranking = order,
               slope = slope[1], slope_low = slope[2], slope_high = slope[3])
  }))
}

draw_reliability <- function(runs, systems) function() {
  par(mfrow = c(1, length(systems)), mar = c(3.8, 3.4, 4.2, 0.8))
  for (s in systems) {
    mine <- runs[runs$system == s & !is.na(runs$confidence), ]
    bins <- cut(mine$confidence, seq(0, 1, 0.2), include.lowest = TRUE, labels = FALSE)
    x <- tapply(mine$confidence, bins, mean)
    y <- tapply(mine$right, bins, mean)
    n <- tapply(mine$right, bins, length)
    plot(NA, xlim = c(0, 1), ylim = c(0, 1), axes = FALSE, xlab = "confidence", ylab = "", asp = 1)
    abline(h = seq(0, 1, 0.25), col = INK["grid"], lwd = 1)
    segments(0, 0, 1, 1, col = INK["quiet"], lwd = 1.5, lty = "64")
    axis(1, c(0, 0.5, 1), percent(c(0, 0.5, 1)), lwd = 0)
    axis(2, c(0, 0.5, 1), percent(c(0, 0.5, 1)), lwd = 0)
    points(x, y, pch = 21, bg = SERIES[1], col = INK["surface"], lwd = 2, cex = 1 + 2.2 * sqrt(n / max(n)), xpd = NA)
    title_of(NAMES[s], "right, by stated confidence")
  }
}
