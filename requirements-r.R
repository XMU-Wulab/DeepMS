# R dependencies for DeepMS built-in R workflows.
# Run from the project root with:
#   Rscript requirements-r.R
#
# DeepMDRB is not required. The background-removal logic used by DeepMS is
# inlined in ms_agent/r_scripts/qual_background_remove.R.

options(repos = c(CRAN = "https://cloud.r-project.org"))

cran_packages <- c(
  "optparse",
  "dplyr",
  "data.table",
  "png",
  "progressr",
  "future",
  "future.apply",
  "stringr",
  "purrr",
  "tibble",
  "glue",
  "tidyverse"
)

bioc_packages <- c(
  "xcms",
  "MsExperiment",
  "Spectra",
  "MSnbase"
)

missing_cran <- cran_packages[
  !vapply(cran_packages, requireNamespace, logical(1), quietly = TRUE)
]
if (length(missing_cran) > 0) {
  install.packages(missing_cran)
}

if (!requireNamespace("BiocManager", quietly = TRUE)) {
  install.packages("BiocManager")
}

missing_bioc <- bioc_packages[
  !vapply(bioc_packages, requireNamespace, logical(1), quietly = TRUE)
]
if (length(missing_bioc) > 0) {
  BiocManager::install(missing_bioc, ask = FALSE, update = FALSE)
}

message("DeepMS R dependencies are ready.")
