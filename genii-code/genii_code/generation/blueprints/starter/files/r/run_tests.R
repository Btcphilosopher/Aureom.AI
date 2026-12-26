# Runs testthat without installing the package and writes one JSON record per test.
suppressPackageStartupMessages({
  library(testthat)
  library(jsonlite)
})
args <- commandArgs(trailingOnly = FALSE)
here <- dirname(sub("^--file=", "", grep("^--file=", args, value = TRUE)))
env <- new.env(parent = globalenv())
for (f in list.files(file.path(here, "R"), pattern = "[.][Rr]$", full.names = TRUE)) sys.source(f, envir = env)
results <- test_dir(file.path(here, "tests", "testthat"), env = env, reporter = "summary", stop_on_failure = FALSE)
rows <- lapply(results, function(t) {
  bad <- Filter(function(x) inherits(x, c("expectation_failure", "expectation_error")), t$results)
  skipped <- length(Filter(function(x) inherits(x, "expectation_skip"), t$results)) > 0
  list(
    file = t$file, name = t$test, seconds = t$real,
    status = if (length(bad) > 0) "failed" else if (skipped) "skipped" else "passed",
    message = paste(vapply(bad, function(x) format(x), character(1)), collapse = "\n")
  )
})
write_json(rows, file.path(here, "test-results.json"), auto_unbox = TRUE)
quit(status = if (any(vapply(rows, function(r) r$status == "failed", logical(1)))) 1 else 0)
