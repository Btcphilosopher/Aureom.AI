test_that("moments match their definitions", {
  x <- c(1, 2, 3, 4, 5, 6, 7, 20)
  d <- describe(x)
  expect_equal(d$mean, mean(x))
  expect_equal(d$standard_deviation, sqrt(mean((x - mean(x))^2)))
  expect_gt(d$skewness, 1)
})

test_that("a normal sample looks normal and a heavy-tailed one does not", {
  set.seed(1)
  expect_lt(describe(rnorm(20000))$jarque_bera, 10)
  expect_gt(describe(rt(20000, df = 3))$jarque_bera, 1000)
})

test_that("persistence recovers the time constant of a first-order process", {
  set.seed(2)
  rate <- 10
  x <- as.numeric(arima.sim(list(ar = exp(-1 / (rate * 20))), n = 200000))
  expect_equal(persistence(x, rate)$time_constant, 20, tolerance = 0.15)
})

test_that("missing readings are skipped, not treated as zero", {
  set.seed(3)
  x <- as.numeric(arima.sim(list(ar = 0.9), n = 20000))
  x[seq(1, 20000, by = 50)] <- NA
  expect_equal(persistence(x, 1)$lag_one, 0.9, tolerance = 0.02)
})

test_that("one long disturbance counts once", {
  x <- c(rep(0, 100), rep(1, 20), rep(0, 5), rep(2, 5), rep(0, 100), 1.5, rep(0, 50))
  expect_equal(decluster(x, 0.5, gap = 10), c(2, 1.5))
  expect_equal(decluster(x, 5, gap = 10), numeric(0))
})

test_that("the Pareto fit recovers known parameters", {
  set.seed(4)
  shape <- 0.1
  scale <- 0.05
  sample <- scale / shape * (runif(50000)^(-shape) - 1)
  fit <- fit_gpd(sample)
  expect_equal(fit$shape, shape, tolerance = 0.15)
  expect_equal(fit$scale, scale, tolerance = 0.05)
})

test_that("return levels grow with the period and say when they extrapolate too far", {
  set.seed(5)
  x <- as.numeric(arima.sim(list(ar = 0.99), n = 200000)) * 0.01
  tail <- return_level(x, rate = 10)
  expect_true(tail$fitted)
  level <- vapply(tail$levels, function(l) l$deviation, numeric(1))
  expect_true(all(diff(level) > 0))
  expect_equal(vapply(tail$levels, function(l) l$reliable, logical(1)), c(TRUE, TRUE, FALSE))
})

test_that("too few disturbances give a reason instead of a number", {
  tail <- return_level(c(rep(0, 1000), 1, rep(0, 1000)), rate = 10)
  expect_false(tail$fitted)
  expect_match(tail$reason, "fewer than 10")
})
