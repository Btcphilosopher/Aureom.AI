# What the analyses share: reading the tables, tables in Markdown, and one look for all figures.

# Not written as c(single = ..., recursive = ...): `recursive` is an argument of c() itself.
NAMES <- setNames(c("A single pass", "B self-revision", "V majority vote", "C recursive", "D parallel", "E full"),
                  c("single", "multi_pass", "vote", "recursive", "parallel", "full"))
INK <- c(surface = "#ffffff", text = "#191919", quiet = "#666666", grid = "#e6e6e6")
SERIES <- c("#257de0", "#f47230", "#00b894")

read_table <- function(folder, name) {
  path <- file.path(folder, paste0(name, ".csv"))
  if (!file.exists(path)) return(NULL)
  read.csv(path, stringsAsFactors = FALSE)
}

percent <- function(x, digits = 0) ifelse(is.na(x), "-", paste0(formatC(100 * x, format = "f", digits = digits), "%"))
signed <- function(x) ifelse(is.na(x), "-", sprintf("%+.0f", 100 * x))
decimals <- function(x, digits = 2) ifelse(is.na(x), "-", formatC(x, format = "f", digits = digits))

markdown <- function(frame) {
  rows <- apply(frame, 1, function(r) paste0("| ", paste(trimws(r), collapse = " | "), " |"))
  c(paste0("| ", paste(names(frame), collapse = " | "), " |"), paste0("|", strrep("---|", ncol(frame))), rows, "")
}

# One row per problem, one column per system.
wide <- function(runs, value) {
  systems <- intersect(names(NAMES), unique(runs$system))
  tasks <- unique(runs$task)
  sapply(systems, function(s) {
    mine <- runs[runs$system == s, ]
    mine[match(tasks, mine$task), value]
  }, simplify = "matrix")
}

# Intervals from drawing problems with replacement. The problem is the unit, since runs on one problem are related.
bootstrap <- function(x, statistic, rounds = 4000) {
  x <- as.matrix(x)
  draws <- replicate(rounds, statistic(x[sample.int(nrow(x), replace = TRUE), , drop = FALSE]))
  quantile(draws, c(0.025, 0.975), na.rm = TRUE, names = FALSE)
}

figure <- function(folder, name, width, height, draw) {
  dir.create(file.path(folder, "figures"), showWarnings = FALSE)
  png(file.path(folder, "figures", paste0(name, ".png")), width = width, height = height, units = "in", res = 200, bg = INK["surface"])
  par(col.axis = INK["quiet"], col.lab = INK["quiet"], fg = INK["quiet"], cex = 0.85, las = 1, bty = "n", tcl = 0, mgp = c(2.2, 0.5, 0))
  draw()
  invisible(dev.off())
}

title_of <- function(text, note = NULL) {
  mtext(text, side = 3, line = if (is.null(note)) 1 else 1.9, adj = 0, font = 2, col = INK["text"], cex = 1, at = par("usr")[1])
  if (!is.null(note)) mtext(note, side = 3, line = 0.7, adj = 0, col = INK["quiet"], cex = 0.8, at = par("usr")[1])
}
