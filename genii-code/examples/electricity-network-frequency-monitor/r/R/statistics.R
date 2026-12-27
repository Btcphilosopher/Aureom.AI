# Statistics of deviations from nominal frequency, in Hz. NA marks missing readings.

#' Moments and quantiles, with the Jarque-Bera statistic as a measure of non-normality.
describe <- function(x) {
  x <- x[is.finite(x)]
  if (length(x) < 8) stop("at least 8 readings are needed")
  n <- length(x)
  centred <- x - mean(x)
  s2 <- mean(centred^2)
  skewness <- if (s2 > 0) mean(centred^3) / s2^1.5 else 0
  kurtosis <- if (s2 > 0) mean(centred^4) / s2^2 - 3 else 0
  list(
    n = n, mean = mean(x), standard_deviation = sqrt(s2), skewness = skewness, excess_kurtosis = kurtosis,
    jarque_bera = n / 6 * (skewness^2 + kurtosis^2 / 4),
    quantiles = as.list(quantile(x, c(0.001, 0.01, 0.05, 0.5, 0.95, 0.99, 0.999)))
  )
}

#' First-order persistence. The time constant says how long a disturbance typically lasts.
persistence <- function(x, rate) {
  x <- x - mean(x, na.rm = TRUE)
  now <- x[-1]
  before <- x[-length(x)]
  ok <- is.finite(now) & is.finite(before)
  if (sum(ok) < 8) stop("at least 8 consecutive readings are needed")
  phi <- sum(now[ok] * before[ok]) / sum(before[ok]^2)
  list(
    lag_one = phi,
    time_constant = if (phi > 0 && phi < 1) -1 / (rate * log(phi)) else NA_real_
  )
}

#' Separate peaks above a threshold, so that one long disturbance counts once.
#' Readings within `gap` samples of each other belong to the same disturbance.
decluster <- function(x, threshold, gap) {
  above <- which(is.finite(x) & x > threshold)
  if (length(above) == 0) return(numeric(0))
  cluster <- cumsum(c(1, diff(above) > gap))
  as.numeric(tapply(x[above], cluster, max))
}

#' Generalised Pareto distribution fitted by probability-weighted moments (Hosking and Wallis, 1987).
fit_gpd <- function(excess) {
  if (length(excess) < 10) stop("at least 10 exceedances are needed")
  x <- sort(excess)
  n <- length(x)
  a0 <- mean(x)
  a1 <- mean(x * (n - seq_len(n)) / (n - 1))
  list(shape = 2 - a0 / (a0 - 2 * a1), scale = 2 * a0 * a1 / (a0 - 2 * a1))
}

#' Level exceeded on average once per `hours`, from peaks over a high quantile.
#' `reliable` is FALSE when the level lies beyond ten times the observed period.
return_level <- function(x, rate, hours = c(1, 24, 168), quantile_level = 0.98, gap_seconds = 30) {
  size <- abs(x)
  observed_hours <- sum(is.finite(size)) / rate / 3600
  threshold <- unname(quantile(size, quantile_level, na.rm = TRUE))
  peaks <- decluster(size, threshold, gap_seconds * rate)
  base <- list(threshold = threshold, disturbances = length(peaks), observed_hours = observed_hours)
  if (length(peaks) < 10) {
    return(c(base, list(fitted = FALSE, reason = "fewer than 10 separate disturbances", levels = list())))
  }
  fit <- fit_gpd(peaks - threshold)
  per_hour <- length(peaks) / observed_hours
  levels <- lapply(hours, function(h) {
    m <- per_hour * h
    level <- if (abs(fit$shape) < 1e-6) threshold + fit$scale * log(m) else threshold + fit$scale / fit$shape * (m^fit$shape - 1)
    list(hours = h, deviation = max(level, threshold), reliable = h <= 10 * observed_hours)
  })
  c(base, list(fitted = TRUE, shape = fit$shape, scale = fit$scale, levels = levels))
}

#' Everything the Python engine asks for in one call.
analyse <- function(values, rate, nominal, operational, statutory) {
  deviation <- values - nominal
  known <- deviation[is.finite(deviation)]
  list(
    distribution = describe(deviation),
    persistence = persistence(deviation, rate),
    exceedance = list(operational = mean(abs(known) > operational), statutory = mean(abs(known) > statutory)),
    tail = return_level(deviation, rate),
    computed_by = R.version.string
  )
}
