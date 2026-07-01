#!/usr/bin/env Rscript
#
# 定性背景扣除：比较样本与空白 qual_table.csv，按加合物 m/z 与 RT 匹配后剔除背景峰。
# 逻辑内联自 DeepMDRB::remove_background_signals / ppm_judge（Dynamic_background_correction.R）。
#
# 约定：
# - --qual / --background：qual_table.csv（含 RT、MS1mz、MS1_intensity 等列）
# - 输出 --out/qual_table.csv
#
# Agent 侧：--directory 与 --out 由 Python 传入（如 out 下 qual_subtract 等子目录）。

suppressWarnings(suppressMessages({
  library(optparse)
  library(dplyr)
  library(data.table)
}))

# --- inlined from DeepMDRB/R/utils.r ---
ppm_judge <- function(numeric1, numeric2, ppm = 10) {
  abs(numeric2 - numeric1) < abs(numeric1 * ppm * 1e-6)
}

# --- inlined from DeepMDRB/R/Dynamic_background_correction.R ---
remove_background_signals <- function(
    sample_path,
    blank_path,
    output_path = NULL,
    mode = "NEG",
    rt_tol = 0.25,
    ppm = 10,
    intensity_ratio = 10
) {
  if (!mode %in% c("POS", "NEG")) {
    stop("mode should be NEG or POS")
  }
  if (!file.exists(sample_path)) {
    stop("Sample file does not exist: ", sample_path)
  }
  if (!file.exists(blank_path)) {
    stop("Blank file does not exist: ", blank_path)
  }
  if (is.null(output_path)) {
    base_name <- tools::file_path_sans_ext(basename(sample_path))
    output_path <- paste0(base_name, "_filtered.csv")
  }

  Sample <- fread(sample_path)
  Blank <- fread(blank_path)

  if (mode == "POS") {
    adduct_M_mass <- c(-1.00783, -18.03437, -22.98977, -38.96371, -42.03437)
    adduct_2M_mass <- c(-1.00783, -18.03437, -22.98977, -38.96371)
  } else {
    adduct_M_mass <- c(1.00783, -44.99765, -59.01330, -34.96885)
    adduct_2M_mass <- c(1.00783, -44.99765)
  }

  Sample$keep <- TRUE
  for (i in seq_len(nrow(Sample))) {
    RT_TXLi <- Sample$RT[i]
    MS1MZ_TXLi <- Sample$MS1mz[i]
    Intensity_TXLi <- Sample$MS1_intensity[i]
    MS1_i_adduct_M <- MS1MZ_TXLi + adduct_M_mass
    MS1_i_adduct_2M <- (MS1MZ_TXLi + adduct_2M_mass) / 2
    MS1_i_adduct_all <- c(MS1_i_adduct_M, MS1_i_adduct_2M)
    MS1_i_mz_adduct_M <- as.vector(outer(MS1_i_adduct_all, adduct_M_mass, "-"))
    MS1_i_mz_adduct_2M <- as.vector(outer(2 * MS1_i_adduct_all, adduct_2M_mass, "-"))
    MS1_i_mz_adduct_all <- unique(c(MS1_i_mz_adduct_M, MS1_i_mz_adduct_2M))
    MS1_i_mz_adduct_all <- MS1_i_mz_adduct_all[MS1_i_mz_adduct_all > 0]

    BP_paired <- Blank %>% dplyr::filter(abs(RT - RT_TXLi) < rt_tol)
    if (nrow(BP_paired) > 0) {
      MS1_mz_i_AdductIon_logic <- Reduce(
        `|`,
        lapply(MS1_i_mz_adduct_all, ppm_judge, numeric2 = BP_paired$MS1mz, ppm = ppm)
      )
      if (sum(MS1_mz_i_AdductIon_logic) != 0) {
        BP_paired <- BP_paired[MS1_mz_i_AdductIon_logic, , drop = FALSE]
        MAX_BP_MS1_intensity <- max(BP_paired$MS1_intensity)
        if (Intensity_TXLi <= intensity_ratio * MAX_BP_MS1_intensity) {
          Sample$keep[i] <- FALSE
        }
      }
    }
  }

  Sample <- Sample %>% dplyr::filter(keep) %>% dplyr::select(-keep)
  fwrite(Sample, output_path, row.names = FALSE)
  invisible(Sample)
}

option_list <- list(
  make_option(c("--directory"), type = "character", default = "", help = "Optional working directory; leave empty to keep the current directory"),
  make_option(c("--qual"), type = "character", default = NULL, help = "Sample qual_table.csv"),
  make_option(c("--background"), type = "character", default = NULL, help = "Background qual_table.csv"),
  make_option(c("--mode"), type = "character", default = "NEG", help = "Ion mode: NEG or POS"),
  make_option(c("--out"), type = "character", default = "out", help = "Output directory")
)
opt <- parse_args(OptionParser(option_list = option_list))

if (nzchar(opt$directory)) {
  setwd(opt$directory)
}

if (is.null(opt$qual)) stop("--qual is required (qual_table.csv)")
if (!file.exists(opt$qual)) stop(paste("qual file not found:", opt$qual))

if (is.null(opt$background)) stop("--background is required (background qual_table.csv)")
if (!file.exists(opt$background)) stop(paste("background file not found:", opt$background))

if (is.null(opt$mode)) stop("--mode is required")

out_dir <- opt$out
dir.create(out_dir, showWarnings = FALSE, recursive = TRUE)

out_csv <- file.path(out_dir, "qual_table.csv")

remove_background_signals(
  sample_path = opt$qual,
  blank_path = opt$background,
  output_path = out_csv,
  mode = opt$mode,
  rt_tol = 0.15,
  ppm = 15,
  intensity_ratio = 10
)

cat("OK: background removed successfully\n")
