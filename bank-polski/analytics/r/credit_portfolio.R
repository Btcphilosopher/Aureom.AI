# Bank Polski · credit portfolio analysis
#
#   Rscript analytics/r/credit_portfolio.R [en|pl] [output directory]
#
# Reads the loan book through psql (BP_DATABASE_URL, read only) and writes report.html, two charts and the tables as CSV.
# It is a second model beside the Python risk engine: the regulatory formula assumes an infinitely fine-grained book,
# the simulation here uses the loans as they are and so shows what the concentration in single names adds.
# Only base R is used. The seed is fixed: the same book gives the same report.

args <- commandArgs(trailingOnly = TRUE)
lang <- if (length(args) >= 1) match.arg(args[1], c("en", "pl")) else "en"
out <- if (length(args) >= 2) args[2] else "analytics/out"
dir.create(out, recursive = TRUE, showWarnings = FALSE)
url <- Sys.getenv("BP_DATABASE_URL", "postgresql://bp_app:dev-app@localhost:5432/bankpolski")
names_of <- list(
  AGRICULTURE = c("Agriculture", "Rolnictwo"), AUTOMOTIVE = c("Automotive", "Motoryzacja"), CONSTRUCTION = c("Construction", "Budownictwo"), ENERGY = c("Energy", "Energetyka"),
  FOOD = c("Food", "Przemysł spożywczy"), FURNITURE = c("Furniture", "Meblarstwo"), HEALTHCARE = c("Healthcare", "Ochrona zdrowia"), IT_SERVICES = c("IT services", "Usługi IT"),
  LOGISTICS = c("Logistics", "Logistyka"), MANUFACTURING = c("Manufacturing", "Przetwórstwo"), REAL_ESTATE = c("Real estate", "Nieruchomości"), RETAIL_TRADE = c("Retail trade", "Handel detaliczny"),
  HOUSEHOLDS = c("Households", "Gospodarstwa domowe"), CONSUMER = c("Consumer loans", "Kredyty konsumpcyjne"), MORTGAGE = c("Mortgages", "Kredyty hipoteczne"), CORPORATE = c("Corporate loans", "Kredyty dla firm"),
  `1` = c("Stage 1", "Etap 1"), `2` = c("Stage 2", "Etap 2"), `3` = c("Stage 3", "Etap 3"))
label_of <- function(codes) sapply(as.character(codes), function(k) if (is.null(names_of[[k]])) k else names_of[[k]][if (lang == "pl") 2 else 1], USE.NAMES = FALSE)
tr <- function(en, pl) if (lang == "pl") pl else en

# The parts of the address go into the environment of this process: no password in the process list or in an error message.
connect_to <- function(url) {
  m <- regmatches(url, regexec("^postgres(?:ql)?://([^:@/]+)(?::([^@]*))?@([^:/?]+)(?::([0-9]+))?/([^?]+)(?:\\?(.*))?$", url, perl = TRUE))[[1]]
  if (!length(m)) stop("BP_DATABASE_URL has to look like postgresql://user:password@host:5432/database")
  Sys.setenv(PGUSER = URLdecode(m[2]), PGPASSWORD = URLdecode(m[3]), PGHOST = m[4], PGPORT = if (nzchar(m[5])) m[5] else "5432", PGDATABASE = m[6],
             PGOPTIONS = "-c default_transaction_read_only=on")
  mode <- regmatches(m[7], regexec("sslmode=([a-z-]+)", m[7]))[[1]]
  if (length(mode)) Sys.setenv(PGSSLMODE = mode[2])
}
connect_to(url)
query <- function(sql) {
  text <- suppressWarnings(system2("psql", c("-X", "-q", "-v", "ON_ERROR_STOP=1", "-c", shQuote(paste0("COPY (", gsub("\\s+", " ", sql), ") TO STDOUT WITH CSV HEADER"))), stdout = TRUE))
  if (!is.null(attr(text, "status"))) stop("the database query failed", call. = FALSE)
  read.csv(text = text, stringsAsFactors = FALSE)
}

book <- query("
  SELECT l.number, l.customer_id, p.segment, l.stage, COALESCE(co.industry, 'HOUSEHOLDS') AS industry,
         v.pd, v.lgd, v.ead * fx.mid(l.currency, core.business_date()) AS ead, v.ecl_pln AS ecl, l.origination_pd, l.start_date, l.maturity_date, v.run_date
  FROM lending.loans l JOIN lending.products p ON p.code = l.product_code LEFT JOIN crm.companies co ON co.customer_id = l.customer_id
  JOIN LATERAL (SELECT * FROM lending.provisions x WHERE x.loan_id = l.id ORDER BY run_date DESC LIMIT 1) v ON true
  WHERE l.status = 'ACTIVE' AND v.ead > 0 ORDER BY l.id")
stopifnot(nrow(book) > 0, all(book$pd >= 0 & book$pd <= 1), all(book$lgd >= 0 & book$lgd <= 1))

# ── asset correlation of the regulatory formula (CRR art. 153 and 154) ──
correlation <- function(segment, pd) {
  w <- function(k) (1 - exp(-k * pd)) / (1 - exp(-k))
  ifelse(segment == "MORTGAGE", 0.15, ifelse(segment == "CONSUMER", 0.03 * w(35) + 0.16 * (1 - w(35)), 0.12 * w(50) + 0.24 * (1 - w(50))))
}
vasicek <- function(pd, rho, q) pnorm((qnorm(pd) + sqrt(rho) * qnorm(q)) / sqrt(1 - rho))

# Loans in default are already provided for; the analysis of future losses covers the performing book.
live <- book[book$stage < 3, ]
live$pd <- pmax(live$pd, 0.0003)
live$rho <- correlation(live$segment, live$pd)
live$el <- live$pd * live$lgd * live$ead

# ── loss distribution over one year: one common factor, customers default as a whole ──
simulate <- function(d, runs, seed = 20260612) {
  set.seed(seed)
  exposure <- aggregate(cbind(loss = lgd * ead) ~ customer_id, d, sum)
  first <- d[match(exposure$customer_id, d$customer_id), ]
  worst <- aggregate(pd ~ customer_id, d, max)
  limit <- qnorm(worst$pd[match(exposure$customer_id, worst$customer_id)])
  a <- sqrt(first$rho); b <- sqrt(1 - first$rho)
  losses <- numeric(runs); block <- 2000
  for (from in seq(1, runs, by = block)) {
    n <- min(block, runs - from + 1)
    z <- rnorm(n)
    # P(default | factor) per customer and run, then one uniform draw each
    p <- pnorm(sweep(outer(z, a, function(z, a) -z * a), 2, limit, `+`) / rep(b, each = n))
    losses[from:(from + n - 1)] <- (matrix(runif(length(p)), n) < p) %*% exposure$loss
  }
  losses
}
runs <- 100000
losses <- simulate(live, runs)
level <- c(0.95, 0.99, 0.999)
VaR <- quantile(losses, level, names = FALSE, type = 1)
ES <- sapply(VaR, function(v) mean(losses[losses >= v]))
formula_var <- sapply(level, function(q) sum(live$ead * live$lgd * vasicek(live$pd, live$rho, q)))
# sampling error of the 99.9% quantile, from the order statistics
band <- sort(losses)[pmin(runs, pmax(1, round(runs * 0.999 + c(-1.96, 1.96) * sqrt(runs * 0.999 * 0.001))))]

# ── do the PDs given at origination fit what happened? ──
years <- pmax(0, as.numeric(as.Date(book$run_date) - as.Date(book$start_date))) / 365.25
chance <- 1 - (1 - pmin(book$origination_pd, 0.9999))^years
poisson_binomial <- function(p) Reduce(function(d, q) c(d * (1 - q), 0) + c(0, d * q), p, 1)
observed <- sum(book$stage == 3)
p_value <- sum(poisson_binomial(chance)[(observed + 1):(length(chance) + 1)])

hhi <- function(x) sum((x / sum(x))^2)
by_customer <- tapply(book$ead, book$customer_id, sum)

# ── tables ──
group <- function(key) {
  s <- split(book, book[[key]])
  data.frame(group = names(s), loans = sapply(s, nrow), exposure = sapply(s, function(d) sum(d$ead)), pd = sapply(s, function(d) weighted.mean(d$pd, d$ead)),
             lgd = sapply(s, function(d) weighted.mean(d$lgd, d$ead)), ecl = sapply(s, function(d) sum(d$ecl)), coverage = sapply(s, function(d) sum(d$ecl) / sum(d$ead)), row.names = NULL)
}
segments <- group("segment"); stages <- group("stage"); industries <- group("industry"); industries <- industries[order(-industries$exposure), ]
tail_table <- data.frame(level = level, simulated = VaR, shortfall = ES, formula = formula_var, difference = VaR - formula_var)
write.csv(segments, file.path(out, "segments.csv"), row.names = FALSE)
write.csv(stages, file.path(out, "stages.csv"), row.names = FALSE)
write.csv(industries, file.path(out, "industries.csv"), row.names = FALSE)
write.csv(tail_table, file.path(out, "loss_quantiles.csv"), row.names = FALSE)

# ── charts ──
mark <- if (lang == "pl") "," else "."
num <- function(x, digits = 0) formatC(x, format = "f", digits = digits, big.mark = if (lang == "pl") "\u00a0" else ",", decimal.mark = mark)
pct <- function(x, digits = 2) paste0(num(100 * x, digits), "%")
mln <- function(x, digits = 1) paste(num(x / 1e6, digits), tr("m", "mln"))
canvas <- function(file, draw) {
  png(file.path(out, file), width = 1500, height = 760, res = 160, type = "cairo")
  par(mar = c(4, 4.2, 1.2, 1.2), las = 1, bty = "n", col.axis = "#5b6675", col.lab = "#2f3b4a", tcl = 0, mgp = c(2.6, .5, 0), cex.axis = .85, cex.lab = .9)
  draw(); invisible(dev.off())
}
canvas("losses.png", function() {
  top <- max(VaR[3], formula_var[3]) * 1.15
  h <- hist(pmin(losses, top), breaks = seq(0, top, length.out = 46), plot = FALSE)
  share <- h$counts / runs
  plot(NA, xlim = c(0, top / 1e6), ylim = c(0, max(share) * 1.08), xlab = tr("Loss in one year (PLN m)", "Strata w ciągu roku (mln zł)"), ylab = tr("Share of simulated years", "Udział symulowanych lat"), axes = FALSE)
  ticks <- pretty(c(0, max(share)), 4); abline(h = ticks, col = "#e7eaee"); axis(2, ticks, paste0(num(100 * ticks), "%"), lwd = 0); axis(1, lwd = 0, lwd.ticks = 0)
  gap <- diff(h$breaks)[1] / 1e6 * .07
  rect(h$breaks[-length(h$breaks)] / 1e6 + gap, 0, h$breaks[-1] / 1e6 - gap, share, col = "#2b62ad", border = NA)
  high <- max(share)
  mean_loss <- mean(losses) / 1e6
  for (l in list(list(mean_loss, tr("Expected loss", "Oczekiwana strata"), .98), list(VaR[2] / 1e6, "VaR 99%", .78), list(VaR[3] / 1e6, "VaR 99.9%", .58))) {
    segments(l[[1]], 0, l[[1]], high * l[[3]], col = "#2f3b4a", lty = 2)
    text(l[[1]], high * l[[3]] + high * .03, paste0(sub(".", mark, l[[2]], fixed = TRUE), ": ", num(l[[1]], 1)), pos = if (l[[1]] > top / 1e6 * .75) 2 else 4, offset = .2, cex = .85, col = "#2f3b4a")
  }
})
canvas("industries.png", function() {
  d <- industries[industries$group != "HOUSEHOLDS", ]; d <- d[rev(seq_len(min(10, nrow(d)))), ]
  par(mar = c(4, 11, 1.2, 4)); share <- d$exposure / sum(book$ead)
  y <- barplot(share, horiz = TRUE, col = "#2b62ad", border = NA, axes = FALSE, space = .45, xlim = c(0, max(share) * 1.12), xlab = tr("Share of the loan book", "Udział w portfelu kredytowym"))
  text(0, y, labels = label_of(d$group), pos = 2, xpd = TRUE, cex = .85, col = "#2f3b4a"); text(share, y, pct(share, 1), pos = 4, xpd = TRUE, cex = .85, col = "#2f3b4a")
})

# ── report ──
table_html <- function(d, heads) {
  cell <- function(x, tag, k) paste0("<", tag, if (k > 1) ' class="n"', ">", x, "</", tag, ">")
  row <- function(v, tag) paste0("<tr>", paste0(mapply(cell, v, tag, seq_along(v)), collapse = ""), "</tr>")
  paste0('<table><thead>', row(heads, "th"), "</thead><tbody>", paste0(apply(d, 1, row, tag = "td"), collapse = "\n"), "</tbody></table>")
}
breakdown <- function(d) table_html(data.frame(label_of(d$group), num(d$loans), mln(d$exposure), pct(d$pd), pct(d$lgd, 1), mln(d$ecl, 2), pct(d$coverage)),
  c("", tr("Loans", "Kredyty"), tr("Exposure, PLN", "Ekspozycja, zł"), "PD", "LGD", tr("Provisions, PLN", "Rezerwy, zł"), tr("Coverage", "Pokrycie")))
picture <- function(file, alt) paste0('<img alt="', alt, '" src="', file, '">')
largest <- max(by_customer) / sum(by_customer)
gap <- VaR[3] / formula_var[3] - 1
day <- function(d) format(as.Date(d), if (lang == "pl") "%d.%m.%Y" else "%d/%m/%Y")

html <- paste0('<!doctype html><html lang="', lang, '"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>', tr("Credit portfolio analysis", "Analiza portfela kredytowego"), ' · Bank Polski</title><style>
body{font:15px/1.55 Lato,"Segoe UI",sans-serif;color:#1c2733;margin:0;background:#fff}main{max-width:900px;margin:0 auto;padding:36px 24px}h1,h2{font-family:"Brygada 1918",Georgia,serif;color:#0a1f3d;line-height:1.2}h1{border-bottom:3px solid #c4122f;padding-bottom:12px}
h2{margin:34px 0 8px}table{border-collapse:collapse;width:100%;margin:12px 0;font-size:14px}th,td{padding:7px 10px;border-bottom:1px solid #dfe4ea;text-align:left}th{background:#eef1f5}.n{text-align:right;font-variant-numeric:tabular-nums}img{width:100%}small{color:#5b6675}</style><main>
<h1>', tr("Credit portfolio analysis", "Analiza portfela kredytowego"), '</h1><p>', tr("As of", "Stan na"), " ", day(max(book$run_date)), " · ", num(nrow(book)), " ", tr("loans", "kredytów"), " · ", mln(sum(book$ead)), ' PLN<br><small>', tr("Synthetic data of the demonstration environment.", "Dane syntetyczne środowiska demonstracyjnego."), '</small></p>
<h2>', tr("Losses in the coming year", "Straty w nadchodzącym roku"), "</h2><p>",
  tr(sprintf("In an average year the performing loans lose PLN %s. In one year out of a thousand they lose PLN %s or more, which is %s of the exposure.", mln(mean(losses)), mln(VaR[3]), pct(VaR[3] / sum(live$ead), 1)),
     sprintf("W przeciętnym roku kredyty regularne przynoszą %s zł strat. Raz na tysiąc lat strata wynosi co najmniej %s zł, czyli %s ekspozycji.", mln(mean(losses)), mln(VaR[3]), pct(VaR[3] / sum(live$ead), 1))), "</p>",
  picture("losses.png", tr("Distribution of the simulated losses", "Rozkład symulowanych strat")),
  table_html(data.frame(pct(level, 1), mln(VaR), mln(ES), mln(formula_var), mln(VaR - formula_var)),
             c(tr("Confidence", "Poziom ufności"), tr("Simulated loss", "Strata symulowana"), tr("Average beyond it", "Średnia powyżej"), tr("Regulatory formula", "Wzór regulacyjny"), tr("Difference", "Różnica"))),
  "<p>", tr(sprintf("At 99.9%% the simulation is %s %s the regulatory formula, which assumes many small loans. The difference is the cost of concentration: the largest customer holds %s of the book.", pct(abs(gap), 0), if (gap >= 0) "above" else "below", pct(largest, 1)),
             sprintf("Przy poziomie 99,9%% symulacja jest o %s %s od wzoru regulacyjnego, który zakłada wiele małych kredytów. Różnica to koszt koncentracji: największy klient ma %s portfela.", pct(abs(gap), 0), if (gap >= 0) "wyższa" else "niższa", pct(largest, 1))),
  " ", tr(sprintf("Sampling error of the 99.9%% figure: %s to %s.", mln(band[1]), mln(band[2])), sprintf("Błąd losowy wartości 99,9%%: od %s do %s.", mln(band[1]), mln(band[2]))), "</p>
<h2>", tr("Concentration", "Koncentracja"), "</h2>", picture("industries.png", tr("Share of each industry", "Udział branż")), "<p>",
  tr(sprintf("Herfindahl index by customer: %s, equal to %s customers of the same size. By industry: %s.", num(hhi(by_customer), 4), num(1 / hhi(by_customer)), num(hhi(industries$exposure), 3)),
     sprintf("Indeks Herfindahla według klientów: %s, co odpowiada %s klientom tej samej wielkości. Według branż: %s.", num(hhi(by_customer), 4), num(1 / hhi(by_customer)), num(hhi(industries$exposure), 3))), "</p>
<h2>", tr("Loan book", "Portfel kredytowy"), "</h2>", breakdown(segments), breakdown(stages), breakdown(industries),
  "<h2>", tr("Do the probabilities of default fit?", "Czy prawdopodobieństwa niewykonania zobowiązania są trafne?"), "</h2><p>",
  tr(sprintf("The PDs given when the loans were granted imply %s defaults until today; %s happened. If the PDs were right, at least that many would occur with a probability of %s.", num(sum(chance), 1), num(observed), pct(p_value, 1)),
     sprintf("PD przypisane przy udzieleniu kredytów oznaczają do dziś %s przypadków niewykonania zobowiązania; wystąpiły: %s. Gdyby PD były trafne, co najmniej tyle przypadków wystąpiłoby z prawdopodobieństwem %s.", num(sum(chance), 1), num(observed), pct(p_value, 1))), " ",
  tr("With so few defaults the test finds only large errors.", "Przy tak małej liczbie przypadków test wykrywa tylko duże błędy."), "</p><p><small>",
  tr(sprintf("Method: one common factor with the asset correlations of CRR art. 153 and 154, %s simulated years, customers default with all their loans, LGD fixed. Loans in stage 3 are left out of the simulation. The figures support the risk department; they are not a regulatory calculation.", num(runs)),
     sprintf("Metoda: jeden wspólny czynnik z korelacjami aktywów według art. 153 i 154 CRR, %s symulowanych lat, klient nie spłaca wszystkich swoich kredytów naraz, stałe LGD. Kredyty w etapie 3 nie wchodzą do symulacji. Dane wspierają departament ryzyka; nie są obliczeniem regulacyjnym.", num(runs))), "</small></p></main></html>")
writeLines(html, file.path(out, "report.html"), useBytes = TRUE)

# ── the simulation has to agree with what is known exactly ──
error <- abs(mean(losses) - sum(aggregate(cbind(loss = lgd * ead) ~ customer_id, live, sum)$loss * aggregate(pd ~ customer_id, live, max)$pd)) / (sd(losses) / sqrt(runs))
if (error > 4) stop(sprintf("the simulated mean is %.1f standard errors away from the exact expected loss", error))
cat(sprintf("%s: expected loss %.2fm, VaR 99.9%% %.2fm (formula %.2fm); mean within %.1f standard errors\n", file.path(out, "report.html"), mean(losses) / 1e6, VaR[3] / 1e6, formula_var[3] / 1e6, error))
