# MRM 批次定量：产物全部写在 --out 指定目录下（result1.csv、result2.csv、figures/）。
# MS Agent「run」：--out 多为「用户 --out/quant/」（仅一批）或「--out/quant/BatchN/」（多批）；mzML 仍在「quant_data」下。
# quant-mrm-extract 无专用 out 时，--out 常为 data_root 侧 BatchN_result（旧约定）。
#
# 静默加载，避免 Bioconductor / xcms / tidyverse 在终端刷屏（与 qual_*.R 一致）
suppressWarnings(suppressPackageStartupMessages(suppressMessages({
  library(MSnbase)
  library(xcms)
  library(tidyverse)
  library(data.table)
  library(optparse)
})))

option_list <- list(
  make_option(
    c("--batch-dir"),
    type = "character",
    metavar = "path",
    help = "Batch directory containing MRM .mzML files (required)"
  ),
  make_option(
    c("--out"),
    type = "character",
    metavar = "path",
    help = "Output directory for result1.csv, result2.csv, and figures/ (required)"
  )
)
opt_parser <- OptionParser(option_list = option_list)
opt <- parse_args(opt_parser)
batch_dir_arg <- opt[["batch-dir"]]
result_path <- opt[["out"]]
if (is.null(batch_dir_arg) || !nzchar(batch_dir_arg) || is.null(result_path) || !nzchar(result_path)) {
  print_help(opt_parser)
  stop("Both --batch-dir and --out are required", call. = FALSE)
}
batch_dir_arg <- path.expand(batch_dir_arg)
result_path <- path.expand(result_path)
if (!dir.exists(batch_dir_arg)) {
  stop("batch-dir does not exist: ", batch_dir_arg, call. = FALSE)
}
dir.create(result_path, recursive = TRUE, showWarnings = FALSE)
setwd(batch_dir_arg)
figure_result_path <- file.path(result_path, "figures")
dir.create(figure_result_path, recursive = TRUE, showWarnings = FALSE)

# MRM 弱峰友好：降低 snthresh / prefilter，保留原 peakwidth（c(2,60) 在 SRM 上会导致 0 峰）
mrm_centwave_param <- CentWaveParam(
  snthresh = 3,
  noise = 50,
  peakwidth = c(0.1, 10),
  prefilter = c(1, 5),
  integrate = 2,
  fitgauss = FALSE,
  mzdiff = -0.001
)

files <- list.files(pattern = "\\.mzML$", ignore.case = TRUE)
files <- str_sort(files, numeric = TRUE)
if (length(files) == 0) {
  stop("No .mzML/.mzml files found in batch-dir: ", batch_dir_arg, call. = FALSE)
}
polarity_list <- list()
precursorMz_list <- list()
productMz_list <- list()

for (file in files) {
  file_name <- tools::file_path_sans_ext(file)
  suppressWarnings({
    MRM <- readSRMData(file)
    polarity_list[[file_name]] <- polarity(MRM)
    precursorMz_list[[file_name]] <- precursorMz(MRM)
    productMz_list[[file_name]] <- productMz(MRM)
  })
}
judge1 <- all(
  vapply(
    polarity_list,
    function(x) identical(x, polarity_list[[1]]),
    logical(1)
  )
)
judge2 <- all(
  vapply(
    precursorMz_list,
    function(x) identical(x, precursorMz_list[[1]]),
    logical(1)
  )
)
judge3 <- all(
  vapply(
    productMz_list,
    function(x) identical(x, productMz_list[[1]]),
    logical(1)
  )
)

if (!(judge1 & judge2 & judge3)) stop("Quantitative files are inconsistent")

polarity <- polarity_list[[1]]
precursor <- precursorMz_list[[1]][, 1]
product <- productMz_list[[1]][, 1]
n_peaks <- length(precursor)
pks <- tibble()

result1_path <- file.path(result_path, "result1.csv")
existing_wide <- NULL
if (file.exists(result1_path)) {
  existing_wide <- fread(result1_path)
}

pk_figures_complete <- function(stem, n) {
  paths <- file.path(figure_result_path, paste0(stem, "-peak", seq_len(n), ".png"))
  all(file.exists(paths))
}

append_pks_from_existing_row <- function(wide_row, file_name, n) {
  out <- tibble()
  for (i in seq_len(n)) {
    pa_col <- paste0("PeakArea_", i)
    int_col <- paste0("Intensity_", i)
    intb <- if (pa_col %in% names(wide_row)) suppressWarnings(as.numeric(wide_row[[pa_col]])) else NA_real_
    maxo <- if (int_col %in% names(wide_row)) suppressWarnings(as.numeric(wide_row[[int_col]])) else NA_real_
    out <- rbind(
      out,
      tibble(
        rt = NA_real_, rtmin = NA_real_, rtmax = NA_real_, into = NA_real_,
        intb = intb, maxo = maxo, sn = NA_real_, file = file_name
      )
    )
  }
  out
}

# 内边距：按图宽/高的比例向内缩，避免贴死右上角；可改 inset_x_frac / inset_y_frac（0~1）
label_mrm_precursor_product <- function(i) {
  inset_x_frac <- 0.035
  inset_y_frac <- 0.045
  u <- par("usr")
  xr <- u[2] - u[1]
  yr <- u[4] - u[3]
  x <- u[2] - inset_x_frac * xr
  y <- u[4] - inset_y_frac * yr
  lab <- sprintf("Precursor m/z: %s\nProduct m/z: %s", precursor[i], product[i])
  text(x, y, labels = lab, adj = c(1, 1), cex = 1.05, xpd = NA)
}

suppressWarnings({
for (file in files){
  file_name <- tools::file_path_sans_ext(file)
  can_skip <- !is.null(existing_wide) &&
    file_name %in% existing_wide$file &&
    pk_figures_complete(file_name, n_peaks)
  if (can_skip) {
    wide_row <- existing_wide %>% filter(file == file_name) %>% slice(1)
    pks <- rbind(pks, append_pks_from_existing_row(wide_row, file_name, n_peaks))
    next
  }
  MRM <- readSRMData(file)
  for (i in 1:length(MRM)){
    tryCatch({
      pk <- findChromPeaks(MRM[i,], param = mrm_centwave_param)
      if (nrow(chromPeaks(pk)) == 0){
        png(paste(figure_result_path, "/", file_name, "-peak", i, ".png", sep = ""), width = 3000, height = 2400, res = 600)
        # xcms plot() 默认会画 main/sub；main/sub 置空去掉标题，略压缩上边距
        par(mar = c(4.5, 4.5, 0.8, 2))
        plot(pk, main = "", sub = "", xlab = "Retention time", ylab = "Intensity")
        dev.off()
        pk_new <- tibble(rt = NA, rtmin = NA, rtmax = NA,  into = NA,  intb = NA, maxo = NA, sn = NA, file = file_name)
        pks <- rbind(pks, pk_new)
      }else{
        png(paste(figure_result_path, "/", file_name, "-peak", i, ".png", sep = ""), width = 3000, height = 2400, res = 600)
        par(mar = c(4.5, 4.5, 0.8, 2))
        plot(pk, main = "", sub = "", xlab = "Retention time", ylab = "Intensity")
        abline(v = chromPeaks(pk)[1,5], lty = 2)
        abline(v = chromPeaks(pk)[1,6], lty = 2)
        dev.off()
        
        pk_new <- chromPeaks(pk) %>%
          as.data.frame() %>%
          as_tibble() %>%
          arrange(desc(into))
        pk_new <- pk_new[1,]
        pk_new <- pk_new %>% select(-any_of(c("mz", "mzmin", "mzmax")))
        pk_new <- pk_new %>% mutate(file = file_name)
        pks <- rbind(pks, pk_new)
      }
    }, error = function(e) {
      pk_new <- tibble(rt = NA, rtmin = NA, rtmax = NA,  into = NA,  intb = NA, maxo = NA, sn = NA, file = file_name)
      pks <<- rbind(pks, pk_new)
    })
  }
}
})
pks$precursor = rep(precursor, times = length(files))
pks$product = rep(product, times = length(files))
pks <- pks %>% select("file", "precursor", "product", "intb", "maxo")
pks <- pks %>% rename("PeakArea" = "intb") %>% rename("Intensity" = "maxo")

pks_wide <- pks %>%
  group_by(file) %>%
  mutate(row_id = row_number()) %>%
  ungroup() %>%
  pivot_wider(
    id_cols = file,
    names_from = row_id,
    values_from = c(precursor, product, PeakArea, Intensity),
    names_sep = "_"
  )

suffixes <- unique(gsub(".*_(\\d+)$", "\\1", colnames(pks_wide)[-1]))
suffixes <- sort(as.numeric(suffixes))

cols <- c(
  "file",
  unlist(lapply(suffixes, function(s) {
    grep(paste0("_", s, "$"), colnames(pks_wide), value = TRUE)
  }))
)
pks_wide <- pks_wide %>% select(any_of(cols))

pks_wide$mode = rep(polarity[1], times = length(files))
pks_wide = pks_wide %>% mutate(mode = ifelse(mode == 1, "positive", "negative"))
pks_wide <- pks_wide %>% select("file", "mode", everything())

fwrite(pks_wide, paste(result_path, "/result1.csv", sep = ""))

# result2：每行一条离子对（precursor × product），行序 = transition 序号 1..length(MRM)，
# 与同批次 figures 下「{mzML 去扩展名}-peak{n}.png」的 n 一致。
pks_wide <- pks %>%
  select(file, precursor, product, PeakArea) %>%  # 只保留需要的列
  pivot_wider(
    names_from = file,     # 每个文件变成一列
    values_from = PeakArea     # 每列的值来自 PeakArea
  )

fwrite(pks_wide, paste(result_path, "/result2.csv", sep = ""))
