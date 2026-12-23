#!/usr/bin/env Rscript
# GENII-CONTINUAL statistical engine.
#
# Usage: Rscript genii_stats.R <command> <input.json> <output.json>
#
# Commands
#   distribution_compare  two-sample tests between real and synthetic (or old and new) columns
#   bayesian_retention    Beta-Binomial posteriors for retained knowledge and P(new version > old version)
#   learning_curve        power-law and exponential learning-curve fits with AIC model selection
#   benchmark_compare     paired comparison of two model versions over tasks (Wilcoxon, t, bootstrap)
#   data_quality          column-level quality profile (missingness, outliers, skew, normality)
#
# Every result carries "engine": "r" so reports can say which engine produced it. The Python bridge
# (genii_continual/infrastructure/stats_engine.py) implements the same commands with SciPy when R is absent.

suppressPackageStartupMessages(library(jsonlite))

args <- commandArgs(trailingOnly = TRUE)
if (length(args) != 3) {
  stop("usage: genii_stats.R <command> <input.json> <output.json>")
}
command <- args[[1]]
input <- fromJSON(args[[2]], simplifyVector = TRUE)
output_path <- args[[3]]

num <- function(x) {
  x <- suppressWarnings(as.numeric(unlist(x)))
  x[is.finite(x)]
}

wasserstein_1d <- function(a, b) {
  # W1 between two empirical distributions = integral of |F_a - F_b|
  grid <- sort(unique(c(a, b)))
  if (length(grid) < 2) return(0)
  fa <- ecdf(a)(grid)
  fb <- ecdf(b)(grid)
  sum(abs(fa - fb)[-length(grid)] * diff(grid))
}

distribution_compare <- function(inp) {
  out <- list()
  for (name in names(inp$columns)) {
    col <- inp$columns[[name]]
    kind <- if (is.null(col$kind)) "numeric" else col$kind
    if (kind == "categorical") {
      a <- as.character(unlist(col$a))
      b <- as.character(unlist(col$b))
      levels <- union(unique(a), unique(b))
      tab <- rbind(table(factor(a, levels = levels)), table(factor(b, levels = levels)))
      tab <- tab[, colSums(tab) > 0, drop = FALSE]
      if (ncol(tab) < 2) {
        out[[name]] <- list(kind = "categorical", statistic = 0, p_value = 1, df = 0)
      } else {
        test <- suppressWarnings(chisq.test(tab, correct = FALSE))
        pa <- tab[1, ] / sum(tab[1, ])
        pb <- tab[2, ] / sum(tab[2, ])
        out[[name]] <- list(kind = "categorical", statistic = unname(test$statistic),
                            p_value = unname(test$p.value), df = unname(test$parameter),
                            total_variation = 0.5 * sum(abs(pa - pb)))
      }
    } else {
      a <- num(col$a)
      b <- num(col$b)
      if (length(a) < 2 || length(b) < 2) {
        out[[name]] <- list(kind = "numeric", ks_statistic = NA, p_value = NA, wasserstein = NA)
        next
      }
      ks <- suppressWarnings(ks.test(a, b, exact = FALSE))
      scale <- sd(a)
      if (!is.finite(scale) || scale == 0) scale <- 1
      out[[name]] <- list(kind = "numeric", ks_statistic = unname(ks$statistic), p_value = unname(ks$p.value),
                          wasserstein = wasserstein_1d(a, b), wasserstein_scaled = wasserstein_1d(a, b) / scale,
                          mean_a = mean(a), mean_b = mean(b), sd_a = sd(a), sd_b = sd(b))
    }
  }
  list(columns = out)
}

bayesian_retention <- function(inp) {
  set.seed(if (is.null(inp$seed)) 7 else inp$seed)
  a0 <- if (is.null(inp$prior_a)) 1 else inp$prior_a
  b0 <- if (is.null(inp$prior_b)) 1 else inp$prior_b
  draws <- if (is.null(inp$draws)) 20000 else inp$draws
  tasks <- list()
  for (name in names(inp$tasks)) {
    t <- inp$tasks[[name]]
    s_new <- t$successes; n_new <- t$trials
    a <- a0 + s_new; b <- b0 + n_new - s_new
    res <- list(posterior_mean = a / (a + b), lower = qbeta(0.025, a, b), upper = qbeta(0.975, a, b),
                successes = s_new, trials = n_new)
    if (!is.null(t$previous_successes)) {
      ap <- a0 + t$previous_successes; bp <- b0 + t$previous_trials - t$previous_successes
      new_draws <- rbeta(draws, a, b)
      old_draws <- rbeta(draws, ap, bp)
      res$p_improved <- mean(new_draws > old_draws)
      res$expected_change <- mean(new_draws - old_draws)
      res$p_degraded_beyond <- mean(old_draws - new_draws > (if (is.null(inp$tolerance)) 0.03 else inp$tolerance))
    }
    tasks[[name]] <- res
  }
  list(tasks = tasks)
}

learning_curve <- function(inp) {
  x <- num(inp$x)
  y <- num(inp$y)
  n <- length(x)
  fits <- list()
  if (n < 4) return(list(fits = fits, best = NULL, n = n))
  aic <- function(rss, k) n * log(max(rss, 1e-12) / n) + 2 * k
  power <- tryCatch({
    m <- nls(y ~ a - b * x^(-c), start = list(a = max(y), b = max(y) - min(y) + 1e-3, c = 0.5),
             algorithm = "port", lower = c(-Inf, -Inf, 1e-4), upper = c(Inf, Inf, 5),
             control = nls.control(maxiter = 500, warnOnly = TRUE))
    p <- coef(m)
    list(a = unname(p["a"]), b = unname(p["b"]), c = unname(p["c"]), rss = sum(residuals(m)^2),
         aic = aic(sum(residuals(m)^2), 3), asymptote = unname(p["a"]))
  }, error = function(e) NULL)
  if (!is.null(power)) fits$power <- power
  expo <- tryCatch({
    m <- nls(y ~ a - b * exp(-c * x), start = list(a = max(y), b = max(y) - min(y) + 1e-3, c = 0.3),
             algorithm = "port", lower = c(-Inf, -Inf, 1e-5), upper = c(Inf, Inf, 10),
             control = nls.control(maxiter = 500, warnOnly = TRUE))
    p <- coef(m)
    list(a = unname(p["a"]), b = unname(p["b"]), c = unname(p["c"]), rss = sum(residuals(m)^2),
         aic = aic(sum(residuals(m)^2), 3), asymptote = unname(p["a"]))
  }, error = function(e) NULL)
  if (!is.null(expo)) fits$exponential <- expo
  best <- NULL
  if (length(fits) > 0) {
    aics <- sapply(fits, function(f) f$aic)
    best <- names(fits)[which.min(aics)]
  }
  list(fits = fits, best = best, n = n)
}

benchmark_compare <- function(inp) {
  set.seed(if (is.null(inp$seed)) 7 else inp$seed)
  a <- num(inp$a)
  b <- num(inp$b)
  n <- min(length(a), length(b))
  a <- a[seq_len(n)]; b <- b[seq_len(n)]
  d <- b - a
  res <- list(n = n, mean_difference = if (n > 0) mean(d) else NA)
  if (n >= 2 && any(d != 0)) {
    w <- suppressWarnings(wilcox.test(b, a, paired = TRUE, exact = FALSE))
    res$wilcoxon_p <- unname(w$p.value)
    if (sd(d) > 0) {
      tt <- t.test(b, a, paired = TRUE)
      res$t_statistic <- unname(tt$statistic)
      res$t_p <- unname(tt$p.value)
    }
    boots <- replicate(if (is.null(inp$bootstrap)) 4000 else inp$bootstrap, mean(sample(d, n, replace = TRUE)))
    res$ci_lower <- unname(quantile(boots, 0.025))
    res$ci_upper <- unname(quantile(boots, 0.975))
  } else {
    res$wilcoxon_p <- 1
  }
  res
}

data_quality <- function(inp) {
  out <- list()
  for (name in names(inp$columns)) {
    raw <- unlist(inp$columns[[name]])
    total <- length(raw)
    x <- num(raw)
    missing <- total - length(x)
    res <- list(n = total, missing_fraction = if (total > 0) missing / total else 0)
    if (length(x) >= 3) {
      q <- quantile(x, c(0.25, 0.75))
      iqr <- q[2] - q[1]
      res$outlier_fraction <- mean(x < q[1] - 1.5 * iqr | x > q[2] + 1.5 * iqr)
      m <- mean(x); s <- sd(x)
      if (s > 0) {
        res$skewness <- mean(((x - m) / s)^3)
        res$excess_kurtosis <- mean(((x - m) / s)^4) - 3
      }
      if (length(x) >= 8 && length(unique(x)) > 2) {
        sample_x <- if (length(x) > 5000) x[seq(1, length(x), length.out = 5000)] else x
        res$shapiro_p <- tryCatch(unname(shapiro.test(sample_x)$p.value), error = function(e) NA)
      }
    }
    out[[name]] <- res
  }
  list(columns = out)
}

result <- switch(command,
  distribution_compare = distribution_compare(input),
  bayesian_retention = bayesian_retention(input),
  learning_curve = learning_curve(input),
  benchmark_compare = benchmark_compare(input),
  data_quality = data_quality(input),
  stop(paste("unknown command", command))
)
result$engine <- "r"
result$r_version <- R.version.string
write(toJSON(result, auto_unbox = TRUE, digits = NA, null = "null", na = "null"), output_path)
