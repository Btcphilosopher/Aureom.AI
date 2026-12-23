#!/usr/bin/env Rscript
# Statistical evaluation of a benchmark: Rscript r/analyse.R results/NAME
# Reads the CSV files that `genii-recursive bench` writes. Needs base R only. Writes analysis.md and figures/.

arguments <- commandArgs()
here <- dirname(normalizePath(sub("^--file=", "", grep("^--file=", arguments, value = TRUE)[1])))
folder <- commandArgs(trailingOnly = TRUE)[1]
if (is.na(folder)) stop("Usage: Rscript analyse.R FOLDER")
for (part in c("common", "comparison", "calibration", "performance")) source(file.path(here, paste0(part, ".R")))

set.seed(2026)
runs <- read_table(folder, "runs")
cycles <- read_table(folder, "cycles")
changes <- read_table(folder, "changes")
if (is.null(runs)) stop("There is no runs.csv in ", folder)
n <- length(unique(runs$task))
out <- c("# Statistical analysis", "", paste0("Written by `r/analyse.R` from ", n, " problems, each solved by every system."), "")

accuracy <- accuracy_of(runs)
out <- c(out, "## Accuracy", "", "Intervals are 95% Wilson intervals.", "", markdown(data.frame(
  System = NAMES[accuracy$system], Right = paste0(accuracy$right, " of ", accuracy$problems), Accuracy = percent(accuracy$accuracy),
  Interval = paste0(percent(accuracy$low), " to ", percent(accuracy$high)), `Tokens each` = formatC(accuracy$tokens, format = "d", big.mark = ","),
  check.names = FALSE)))
figure(folder, "accuracy", 6.4, 3.4, draw_accuracy(accuracy))
figure(folder, "cost", 6.4, 3.8, draw_cost(accuracy))

if (all(c("domain", "held_out") %in% names(runs))) {
  out <- c(out, "## By kind of problem", "", "Programming tasks have no kinds, so each of them counts as new or seen by itself.", "", markdown(accuracy_by_group(runs)))
}

if ("single" %in% runs$system && length(unique(runs$system)) > 1) {
  tests <- compare_systems(runs)
  needed <- mapply(problems_needed, tests$better, tests$worse, n)
  out <- c(out, "## Against the single pass", "",
    "Difference in percentage points, with a bootstrap interval over problems. p is McNemar's exact test, corrected for testing",
    "several systems (Holm). The chance is the posterior probability that the system wins more of the problems on which the two differ.",
    "The last column is the number of problems that a difference of this size needs to be found with 80% power.", "",
    markdown(data.frame(System = NAMES[tests$system], Difference = signed(tests$difference),
      Interval = paste(signed(tests$low), "to", signed(tests$high)), `Only it is right` = tests$better, `Only A is right` = tests$worse,
      p = decimals(tests$p_corrected, 3), Chance = percent(tests$chance), `Problems needed` = ifelse(is.na(needed), "-", needed),
      check.names = FALSE)))
}

if (!is.null(cycles)) {
  gain <- marginal_gain(cycles)
  if (!is.null(gain)) {
    out <- c(out, "## What each further cycle adds", "", "Percentage points of accuracy, with a bootstrap interval over problems.", "",
      markdown(data.frame(System = NAMES[gain$system], Cycle = gain$cycle, Before = percent(gain$before), After = percent(gain$after),
        Gain = signed(gain$gain), Interval = paste(signed(gain$low), "to", signed(gain$high)), Repaired = gain$repaired, Broken = gain$broken,
        `Extra tokens` = formatC(gain$extra_tokens, format = "d", big.mark = ","), check.names = FALSE)))
    figure(folder, "cycles", 6.4, 3.6, draw_cycles(cycles))
  }
}

if (!is.null(changes)) {
  work <- rewriting(changes)
  out <- c(out, "## Rewriting, and deciding whether to keep it", "",
    "Counted over single rewrites. The systems C and E verify a rewrite and may refuse it; B always takes it.", "",
    markdown(data.frame(System = NAMES[work$system], Rewrites = work$rewrites, `Wrong before` = work$wrong_before, Repaired = work$repaired,
      `of these kept` = work$repaired_kept, `Right before` = work$right_before, Broken = work$broken, `of these kept ` = work$broken_kept,
      check.names = FALSE)))
}

belief <- calibration_table(runs)
if (!is.null(belief)) {
  out <- c(out, "## Calibration", "",
    "A and B state their own confidence, V uses the share of its votes, C, D and E use the evidence model fitted to training problems.",
    "Ranking is the chance that a right answer has a higher confidence than a wrong one; 50% is guessing. The slope of the Bayesian",
    "recalibration is 1 for a well-calibrated system, and below 1 when the confidence is more extreme than the evidence allows.", "",
    markdown(data.frame(System = NAMES[belief$system], Confidence = percent(belief$confidence), Accuracy = percent(belief$accuracy),
      `Too sure by` = signed(belief$gap), Interval = paste(signed(belief$gap_low), "to", signed(belief$gap_high)), Brier = decimals(belief$brier),
      Ranking = percent(belief$ranking), Slope = paste0(decimals(belief$slope), " (", decimals(belief$slope_low), " to ", decimals(belief$slope_high), ")"),
      check.names = FALSE)))
  shown <- intersect(c("single", "recursive", "full"), belief$system)
  if (length(shown)) figure(folder, "calibration", 2.6 * length(shown), 3, draw_reliability(runs, shown))
}

writeLines(out, file.path(folder, "analysis.md"))
cat(out, sep = "\n")
