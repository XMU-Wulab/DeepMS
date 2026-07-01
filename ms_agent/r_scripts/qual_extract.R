#!/usr/bin/env Rscript
#
# 这是一个“接入 MS Agent 的 R qual_data提取模板”。
# 约定：
# - 从 --qual 读入质谱.mzml文件
# - 输出到 --out 目录：
#   - qual_table.csv (可选；若你想清洗/标准化表结构)
#   - qual_summary.csv (可选；Python 会自己做一份，但你也可以覆盖它)
#   - figures/qual_*.png (可选)
#
# 命令示例：
#   Rscript ms_agent/r_scripts/qual_example.R --qual your_qual.csv --out out
#
# Agent 侧：通常传 --directory=<项目或 out 根>，--out=<本步结果子目录，如 .../qual_extract_sample>。
#

suppressWarnings(suppressMessages({
  library(optparse)
  library(dplyr)
  library(data.table)
  library(glue)
  library(MsExperiment)
  library(purrr)
  library(Spectra)
  library(tibble)
  library(xcms)
}))

ppm_judge <- function(numeric1, numeric2, ppm = 10) {
  abs(numeric2 - numeric1) < abs(numeric1 * ppm * 1e-6)
}

MS2_search <- function(MS1_df, RT2, pmz, rt_scan = 6, ppm = 10) {
  MS2_Index <- c()

  for (i in seq_len(nrow(MS1_df))) {
    judge1 <- abs(MS1_df$rt[i] - RT2) < rt_scan
    judge2 <- ppm_judge(MS1_df$mz[i], pmz, ppm = ppm)
    MS2_Index_i <- which(judge1 & judge2)

    if (length(MS2_Index_i) == 0) {
      MS2_Index <- append(MS2_Index, 0)
    } else if (length(MS2_Index_i) > 1) {
      distances <- abs(RT2[MS2_Index_i] - MS1_df$rt[i])
      MS2_Index <- append(MS2_Index, MS2_Index_i[which.min(distances)])
    } else {
      MS2_Index <- append(MS2_Index, MS2_Index_i[1])
    }
  }

  MS2_Index
}

Isotope_process_MS2 <- function(df) {
  if (nrow(df) == 2) {
    df$rowindex <- seq_len(nrow(df))
    df <- df %>% arrange(MS2mz_all)
    if (df$MS2intensity_all[1] > df$MS2intensity_all[2]) {
      df$keep[2] <- FALSE
    }
    df <- df %>% arrange(rowindex) %>% select(-rowindex)
  }

  if (nrow(df) == 3) {
    df$rowindex <- seq_len(nrow(df))
    df <- df %>% arrange(MS2mz_all)
    if (df$MS2intensity_all[1] > df$MS2intensity_all[2]) {
      df$keep[2] <- FALSE
      if (df$MS2intensity_all[2] > df$MS2intensity_all[3]) {
        df$keep[3] <- FALSE
      }
    }
    df <- df %>% arrange(rowindex) %>% select(-rowindex)
  }

  if (nrow(df) == 4) {
    df$rowindex <- seq_len(nrow(df))
    df <- df %>% arrange(MS2mz_all)
    if (df$MS2intensity_all[1] > df$MS2intensity_all[2]) {
      df$keep[2] <- FALSE
      if (df$MS2intensity_all[2] > df$MS2intensity_all[3]) {
        df$keep[3] <- FALSE
        if (df$MS2intensity_all[3] > df$MS2intensity_all[4]) {
          df$keep[4] <- FALSE
        }
      }
    }
    df <- df %>% arrange(rowindex) %>% select(-rowindex)
  }

  df
}

MS2_Isotope_refine <- function(MS2_df, delta_isotope, Isotope_refine_ppm = 10) {
  MS2_df$keep <- TRUE

  for (j in seq_len(nrow(MS2_df))) {
    MS2_mz_j <- MS2_df$MS2mz_all[j]
    MS2_mz_j_Isotope1 <- MS2_mz_j + delta_isotope
    MS2_mz_j_Isotope2 <- MS2_mz_j + 2 * delta_isotope
    MS2_mz_j_Isotope3 <- MS2_mz_j + 3 * delta_isotope
    MS2_mz_j_Isotope1_logic <- MS2_mz_j_Isotope1 %>%
      ppm_judge(numeric2 = MS2_df$MS2mz_all, ppm = Isotope_refine_ppm)

    if (sum(MS2_mz_j_Isotope1_logic) > 0) {
      MS2_mz_j_Isotope2_logic <- MS2_mz_j_Isotope2 %>%
        ppm_judge(numeric2 = MS2_df$MS2mz_all, ppm = Isotope_refine_ppm)

      if (sum(MS2_mz_j_Isotope2_logic) > 0) {
        MS2_mz_j_Isotope3_logic <- MS2_mz_j_Isotope3 %>%
          ppm_judge(numeric2 = MS2_df$MS2mz_all, ppm = Isotope_refine_ppm)

        if (sum(MS2_mz_j_Isotope3_logic) > 0) {
          MS2_mz_j_Isotope_logic <- MS2_mz_j_Isotope1_logic | MS2_mz_j_Isotope2_logic | MS2_mz_j_Isotope3_logic
        } else {
          MS2_mz_j_Isotope_logic <- MS2_mz_j_Isotope1_logic | MS2_mz_j_Isotope2_logic
        }
      } else {
        MS2_mz_j_Isotope_logic <- MS2_mz_j_Isotope1_logic
      }

      MS2_mz_j_Isotope_logic[j] <- TRUE
      MS2_df[MS2_mz_j_Isotope_logic, ] <- Isotope_process_MS2(MS2_df[MS2_mz_j_Isotope_logic, ])
    }
  }

  MS2_df %>% filter(keep == TRUE) %>% select(-keep)
}

process_data <- function(file_name,
                         mode = "NEG",
                         output_file = NULL,
                         peakwidth = c(10, 50),
                         snthresh = 25,
                         noise = 0,
                         prefilter = c(7, 100000),
                         Isotope_refine_ppm = 15,
                         MS2_search_ppm = 10,
                         MS2_search_t = 0.1) {
  if (!file.exists(file_name)) {
    stop("Input file does not exist: ", file_name)
  }

  if (!mode %in% c("POS", "NEG")) {
    stop("mode must be either 'POS' or 'NEG'")
  }

  if (is.null(output_file)) {
    base_name <- tools::file_path_sans_ext(basename(file_name))
    output_file <- paste0(base_name, "-processed.csv")
  }

  required_packages <- c("xcms", "MsExperiment", "Spectra", "data.table", "glue", "purrr", "tibble", "dplyr")
  for (pkg in required_packages) {
    if (!requireNamespace(pkg, quietly = TRUE)) {
      stop("Package '", pkg, "' is required but not installed")
    }
  }

  dda_data <- MsExperiment::readMsExperiment(file_name)
  cwp <- CentWaveParam(
    ppm = 20,
    peakwidth = peakwidth,
    noise = noise,
    prefilter = prefilter,
    integrate = 2,
    snthresh = snthresh,
    fitgauss = FALSE
  )
  dda_data_peaks <- findChromPeaks(dda_data, param = cwp)
  #mpp <- MergeNeighboringPeaksParam(expandRt = 4, minProp = 0.75)
  #dda_data_peaks <- refineChromPeaks(dda_data_peaks, param = mpp)

  base_metrics <- chromPeaks(dda_data_peaks) %>% as_tibble()
  #beta_metrics <- chromPeakSummary(dda_data_peaks, BetaDistributionParam()) %>% as_tibble()
  MS1_extracted <- base_metrics

  delta_isotopes <- c(1.00335)
  MS1_signals_all_refined <- MS1_extracted

  RT2 <- dda_data %>% Spectra::filterMsLevel(2) %>% .@spectra %>% .@backend %>% .@spectraData %>% .@listData %>% .$rtime
  pmz <- dda_data[1] %>% spectra() %>% Spectra::filterMsLevel(2) %>% precursorMz()
  mz2 <- Spectra::mz(dda_data[1] %>% spectra() %>% Spectra::filterMsLevel(2))
  intensity2 <- Spectra::intensity(dda_data[1] %>% spectra() %>% Spectra::filterMsLevel(2))

  MS1_signals_all_refined$MS2 <- NA
  MS2_search_Index <- MS2_search(
    MS1_signals_all_refined,
    RT2,
    pmz,
    rt_scan = MS2_search_t * 60,
    ppm = MS2_search_ppm
  )

  for (i in seq_along(MS2_search_Index)) {
    if (MS2_search_Index[i] != 0) {
      MS1_MS2_all <- tibble(
        MS1mz = pmz[MS2_search_Index[i]],
        MS2mz_all = mz2[MS2_search_Index[i]] %>% unlist(),
        MS2intensity_all = intensity2[MS2_search_Index[i]] %>% unlist()
      )
      MS1_MS2_all <- MS1_MS2_all %>% dplyr::filter(MS2mz_all >= 0.2 * MS1mz & MS2mz_all < (floor(MS1mz) - 14))
      MS1_MS2_all <- MS1_MS2_all %>%
        dplyr::mutate(MDF = abs(floor((MS2mz_all %% 1) * 1000) - floor((MS1mz %% 1) * 1000))) %>%
        dplyr::filter(MDF < 400)

      if (nrow(MS1_MS2_all) > 0) {
        MS1_MS2_all$label <- seq_len(nrow(MS1_MS2_all))
        MS2_Isotope_refined <- list()
        label <- list()
        for (j in seq_along(delta_isotopes)) {
          MS2_Isotope_refined[[j]] <- MS2_Isotope_refine(MS1_MS2_all, delta_isotopes[j], Isotope_refine_ppm)
          label[[j]] <- MS2_Isotope_refined[[j]]$label
        }
        label_unique <- Reduce(intersect, label)
        MS2_signals_Isotope_refined <- MS1_MS2_all %>% dplyr::filter(label %in% label_unique)
        MS1_MS2_all <- MS2_signals_Isotope_refined %>% dplyr::select(-label)
        ms2_intensity_max <- max(MS1_MS2_all$MS2intensity_all, na.rm = TRUE)
        MS1_MS2_all <- MS1_MS2_all %>% dplyr::mutate(MS2intensity_all = MS2intensity_all / ms2_intensity_max * 100)
        MS1_MS2_all <- MS1_MS2_all %>% slice_max(MS2intensity_all, n = 10)
        MS1_MS2_all <- MS1_MS2_all %>% arrange(desc(MS2mz_all))
        MS1_MS2_all <- MS1_MS2_all %>%
          dplyr::mutate(
            MS2mz_all = sprintf("%.4f", round(MS2mz_all, 4)),
            MS2intensity_all = round(MS2intensity_all, 1)
          )
        ms2_vec <- MS1_MS2_all %>%
          dplyr::mutate(vec = glue("{MS2mz_all}({MS2intensity_all}%)")) %>%
          pull(vec) %>%
          paste(collapse = "; ")
        MS1_signals_all_refined$MS2[i] <- ms2_vec
      }
    }
  }

  MS1_signals_all_refined <- MS1_signals_all_refined %>% dplyr::mutate(rt = as.numeric(rt), rt = round(rt / 60, 3))
  MS1_signals_all_refined <- MS1_signals_all_refined %>% dplyr::mutate(maxo = round(maxo, 0))
  MS1_signals_all_refined <- MS1_signals_all_refined %>% dplyr::mutate(mz = sprintf("%.4f", round(mz, 4)))
  MS1_signals_all_refined <- MS1_signals_all_refined %>% dplyr::select(rt, mz, maxo, MS2)
  names(MS1_signals_all_refined) <- c("RT", "MS1mz", "MS1_intensity", "MS2")
  MS1_signals_all_refined <- MS1_signals_all_refined %>% arrange(RT)

  data.table::fwrite(MS1_signals_all_refined, output_file, row.names = FALSE)

  message("Processing completed. Results saved to: ", output_file)

  invisible(MS1_signals_all_refined)
}

option_list <- list(
  make_option(c("--directory"), type="character", default="", help="Optional working directory; leave empty to keep the current directory"),
  make_option(c("--qual"), type="character", default=NULL, help="Input mass spectrometry file in mzML format"),
  make_option(c("--mode"), type="character", default="NEG", help="Ion mode: NEG or POS"),
  make_option(c("--out"), type="character", default="out", help="Output directory")
)
opt <- parse_args(OptionParser(option_list=option_list))

if (nzchar(opt$directory)) {
  setwd(opt$directory)
}

if (is.null(opt$qual)) stop("--qual is required (mzML file)")
if (!file.exists(opt$qual)) stop(paste("qual file not found:", opt$qual))
if (is.null(opt$mode)) stop("--mode is required")

out_dir <- opt$out
dir.create(out_dir, showWarnings = FALSE, recursive = TRUE)

out_csv <- file.path(out_dir, "qual_table.csv")

result <- process_data(
  file_name = opt$qual,
  mode = opt$mode,
  output_file = out_csv,
  peakwidth = c(1, 30),
  snthresh = 25,
  noise = 1000,
  prefilter = c(3, 10000),
  MS2_search_ppm = 50,
  MS2_search_t = 0.1
)

cat("OK: mzML file processed successfully\n")