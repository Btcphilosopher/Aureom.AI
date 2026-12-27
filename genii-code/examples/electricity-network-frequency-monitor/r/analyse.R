# Command used by the Python engine: Rscript analyse.R request.json response.json
suppressPackageStartupMessages(library(jsonlite))
arguments <- commandArgs(trailingOnly = TRUE)
here <- dirname(sub("^--file=", "", grep("^--file=", commandArgs(FALSE), value = TRUE)))
source(file.path(here, "R", "statistics.R"))
request <- fromJSON(arguments[1])
values <- readBin(request$values_file, what = "double", n = request$count, size = 8, endian = "little")
result <- analyse(values, request$rate, request$nominal, request$operational, request$statutory)
write_json(result, arguments[2], auto_unbox = TRUE, digits = NA, na = "null")
