#!/usr/bin/env Rscript
#
# 类别 EIC / MS2 等额外作图。参数与 Agent 一致：
#   --directory  可选，工作目录
#   --out        输出目录（图与中间结果）
#   --mzML / --category / --NPenriched / --topN / --database  见下方 make_option

suppressWarnings(suppressMessages({
  library(optparse)
  library(dplyr)
  library(data.table)
  library(xcms)
  library(MsExperiment)
  library(png)
}))

# 避免并行时 future.globals.maxSize 过小导致报错
options(future.globals.maxSize = 4 * 1024^3)  # 4 GiB，可按需要调大或改小

option_list <- list(
  make_option(c("--directory"), type="character", default="", help="Optional working directory; leave empty to keep the current directory"),
  make_option(c("--mzML"), type="character", default="", help="Optional mzML file path for downstream EIC/MS1/MS2 analysis"),
  make_option(c("--out"), type="character", default="out", help="Output directory"),
  make_option(c("--category"), type="character", default="", help="Category to summarize/display; one of the supported NPClassifier_pathway categories"),
  make_option(c("--NPenriched"), type="character", default="", help="Path to npclassifier_level1_highconf_enriched.csv for category statistics and MS2 figures"),
  make_option(c("--topN"), type="integer", default=5, help="Top N entries for EIC labels and downstream MS2 display (default 5)"),
  make_option(c("--database"), type="character", default="", help="Optional database MS2 spectrum file for mirror MS2 plots")
)
opt <- parse_args(OptionParser(option_list=option_list))

if (nzchar(opt$directory)) {
  setwd(opt$directory)
}

out_dir <- opt$out
dir.create(out_dir, showWarnings = FALSE, recursive = TRUE)

safe_nzchar <- function(x) {
  !is.null(x) && length(x) > 0 && nzchar(x)
}

# 本脚本实际依赖 mzML / NPenriched / category（否则后续无法分析）
if (!safe_nzchar(opt$mzML)) stop("Please provide --mzML (mzML file path)")
if (!safe_nzchar(opt$NPenriched)) stop("Please provide --NPenriched (path to npclassifier_level1_highconf_enriched.csv)")
if (!safe_nzchar(opt$category)) stop("Please provide --category for matching NPClassifier_pathway")
if (!file.exists(opt$mzML)) stop(paste("mzML file not found:", opt$mzML))
if (!file.exists(opt$NPenriched)) stop(paste("NPenriched file not found:", opt$NPenriched))
if (safe_nzchar(opt$database) && !file.exists(opt$database)) stop(paste("database file not found:", opt$database))

MS <- readMsExperiment(opt$mzML)
index <- fread(opt$NPenriched)
index <- index %>% filter(grepl(opt$category, NPClassifier_pathway))
if (nrow(index) == 0) stop(paste0("No entries in NPenriched match category: ", opt$category))
db_ms2 <- NULL
if (safe_nzchar(opt$database)) {
  db_ms2 <- tryCatch(fread(opt$database), error = function(e) NULL)
}

cwp <- CentWaveParam(ppm = 20, peakwidth = c(1, 30), noise = 1000,
                     prefilter = c(3, 10000), integrate = 2, snthresh = 25, 
                     fitgauss = FALSE)

dda_data_peaks <- findChromPeaks(MS, param = cwp)
base_metrics <- chromPeaks(dda_data_peaks) %>% as_tibble()

chr_list <- list()
name_col <- "Identity"
chr_name <- character()
chr_max_int <- numeric()
chr_rt_apex <- numeric()
chr_idx <- integer()
k <- 1
for (i in seq_len(nrow(index))) {
  peak_searched <- base_metrics %>%
    dplyr::filter(
      abs(mz - index$MS1mz[i]) < 0.001,
      abs(rt - index$RT[i] * 60) < 1
    )
  if (nrow(peak_searched) != 0) {
    peak_searched <- peak_searched %>%
      dplyr::mutate(.score = abs(mz - index$MS1mz[i]) + abs(rt - index$RT[i] * 60)) %>%
      dplyr::arrange(.score) %>%
      dplyr::slice(1)
    rtr <- c(peak_searched$rtmin, peak_searched$rtmax)
    mzr <- c(peak_searched$mzmin, peak_searched$mzmax)
    chr_tmp <- chromatogram(
      MS,
      mz = mzr,
      rt = rtr
    )[[1]]

    this_int <- as.numeric(intensity(chr_tmp))
    this_rt <- as.numeric(rtime(chr_tmp))
    L <- suppressWarnings(min(length(this_int), length(this_rt)))
    if (!is.finite(L) || L < 1L) {
      message("Category analysis warning: row ", i, " has an invalid chromatogram length and was skipped.")
      next
    }
    this_int <- this_int[seq_len(L)]
    this_rt <- this_rt[seq_len(L)]
    valid <- is.finite(this_int) & is.finite(this_rt)
    if (!any(valid)) {
      message(
        "Category analysis warning: row ", i,
        " matched chromPeaks, but the ROI had no finite intensity values (often no scans in the window or all NA); skipped."
      )
      next
    }
    w <- which(valid)
    jv <- w[which.max(this_int[w])]
    this_max <- suppressWarnings(as.numeric(this_int[jv]))
    this_apex_rt <- as.numeric(this_rt[jv])

    chr_list[[k]] <- chr_tmp
    this_name <- if (!is.null(name_col)) as.character(index[[name_col]][i]) else paste0("feature_", i)
    if (!nzchar(this_name) || is.na(this_name)) this_name <- paste0("feature_", i)

    chr_name[[k]] <- this_name
    chr_max_int[[k]] <- this_max
    chr_rt_apex[[k]] <- this_apex_rt
    chr_idx[[k]] <- i

    k <- k + 1
  } else {
    message("Category analysis warning: peak ", i, " could not be found.")
  }
}
 
if (length(chr_list) == 0) stop("No peaks were matched in the mzML file; the summary chromatogram cannot be generated.")

rt_grid <- sort(unique(unlist(lapply(chr_list, rtime))))  # seconds
int_mat <- vapply(
  chr_list,
  function(chr) {
    approx(
      x = rtime(chr),
      y = intensity(chr),
      xout = rt_grid,
      yleft = 0,
      yright = 0
    )$y
  },
  numeric(length(rt_grid))
)
int_sum <- rowSums(int_mat)
# 绘图展示统一用分钟（min）
rt_grid_min <- rt_grid / 60
chr_sum <- MSnbase::Chromatogram(
  rtime = rt_grid_min,
  intensity = int_sum
)
safe_cat <- gsub("[^A-Za-z0-9_\\-]+", "_", opt$category)

# 选取 max intensity Top N，并在汇总图上按 apex RT 标注
top_n <- as.integer(opt$topN)
top_n <- min(top_n, length(chr_list))
ord <- order(chr_max_int, decreasing = TRUE)
top_k <- ord[seq_len(top_n)]
top_tbl <- data.table(
  rank = seq_len(top_n),
  feature_row = chr_idx[top_k],
  name = chr_name[top_k],
  rt_apex = chr_rt_apex[top_k],  # seconds（保留原始秒，便于内部计算/回溯）
  rt_apex_min = chr_rt_apex[top_k] / 60,  # minutes（用于绘图展示）
  max_intensity = chr_max_int[top_k]
)

# 若存在 Smiles/Smile 列：为 TopN 追加 smiles（用于画结构）
smiles_col <- if ("Smiles" %in% names(index)) "Smiles" else if ("Smile" %in% names(index)) "Smile" else NULL
if (!is.null(smiles_col)) {
  # feature_row 是 index 中的行号（1-based）
  top_tbl[, smiles := as.character(index[[smiles_col]][feature_row])]
}

# 若存在 MS2 列：为 TopN 追加 ms2（用于画二级谱图）
ms2_col <- if ("MS2" %in% names(index)) "MS2" else NULL
if (!is.null(ms2_col)) {
  top_tbl[, ms2 := as.character(index[[ms2_col]][feature_row])]
}

# 保留关键信息列（若存在则追加到 top_tbl；不存在则填 NA，确保兼容）
# - MS1mz：用于报告/后续定位
if ("MS1mz" %in% names(index)) {
  top_tbl[, MS1mz := suppressWarnings(as.numeric(index[["MS1mz"]][feature_row]))]
} else {
  top_tbl[, MS1mz := NA_real_]
}
# - MS2_similarity_score：用于展示库匹配强度（列名可能略有差异，做容错）
ms2_score_col <- NULL
if ("MS2_similarity_score" %in% names(index)) {
  ms2_score_col <- "MS2_similarity_score"
} else {
  # 容错：大小写/轻微变体
  cand <- names(index)[tolower(names(index)) %in% c("ms2_similarity_score", "ms2_similarityscore", "ms2_sim_score", "ms2_similarity")]
  if (length(cand) > 0) ms2_score_col <- cand[[1]]
}
if (!is.null(ms2_score_col)) {
  top_tbl[, MS2_similarity_score := suppressWarnings(as.numeric(index[[ms2_score_col]][feature_row]))]
} else {
  top_tbl[, MS2_similarity_score := NA_real_]
}

safe_filename <- function(x) {
  x <- as.character(x)
  x <- gsub("[\\r\\n\\t]+", " ", x)
  x <- gsub("[^A-Za-z0-9_\\-\\.]+", "_", x)
  x <- gsub("_+", "_", x)
  x <- gsub("^_+|_+$", "", x)
  if (!nzchar(x)) x <- "na"
  x
}

download_cactus_png <- function(smiles, destfile, width = 220, height = 220) {
  s <- trimws(as.character(smiles))
  if (!nzchar(s) || is.na(s)) return(FALSE)
  # CACTUS: https://cactus.nci.nih.gov/chemical/structure/<smiles>/image
  # URLencode reserved=TRUE 确保如 '/' 等保留字符也被编码
  enc <- URLencode(s, reserved = TRUE)
  url <- paste0(
    "https://cactus.nci.nih.gov/chemical/structure/",
    enc,
    "/image?format=png&width=",
    as.integer(width),
    "&height=",
    as.integer(height)
  )
  ok <- tryCatch({
    suppressWarnings(
      utils::download.file(url, destfile = destfile, mode = "wb", quiet = TRUE)
    )
    file.exists(destfile) && file.info(destfile)$size > 0
  }, error = function(e) FALSE, warning = function(w) {
    # download.file 某些情况下用 warning 抛错误，直接当作失败
    file.exists(destfile) && file.info(destfile)$size > 0
  })
  isTRUE(ok)
}

# 若 SMILES 缺失/不可用：尝试用化合物名称（Identity）从 PubChem 解析 CanonicalSMILES（TXT 返回，无需额外依赖包）
# PUG REST: https://pubchem.ncbi.nlm.nih.gov/rest/pug/compound/name/<name>/property/CanonicalSMILES/TXT
get_smiles_from_name_pubchem <- function(name) {
  nm <- trimws(as.character(name))
  if (!nzchar(nm) || is.na(nm)) return(NA_character_)
  enc <- URLencode(nm, reserved = TRUE)
  url <- paste0(
    "https://pubchem.ncbi.nlm.nih.gov/rest/pug/compound/name/",
    enc,
    "/property/CanonicalSMILES/TXT"
  )
  out <- tryCatch({
    # readLines 失败时会抛 error/warning；统一当作 NA
    suppressWarnings(readLines(url, warn = FALSE))
  }, error = function(e) character(0), warning = function(w) character(0))
  if (length(out) == 0) return(NA_character_)
  smi <- trimws(out[[1]])
  if (!nzchar(smi)) return(NA_character_)
  smi
}

# 获取结构 PNG：优先 smiles；失败则用 name->smiles（PubChem）再尝试
ensure_structure_png <- function(name, smiles, destfile, width = 220, height = 220) {
  # 1) 先按 smiles 下载
  if (!is.null(smiles) && nzchar(trimws(as.character(smiles))) && !is.na(smiles)) {
    ok <- download_cactus_png(smiles, destfile, width = width, height = height)
    if (isTRUE(ok)) return(list(ok = TRUE, smiles = trimws(as.character(smiles)), how = "smiles"))
  }
  # 2) smiles 不行 -> 用名称解析 smiles 再下载
  smi2 <- get_smiles_from_name_pubchem(name)
  if (!is.na(smi2) && nzchar(smi2)) {
    ok2 <- download_cactus_png(smi2, destfile, width = width, height = height)
    if (isTRUE(ok2)) return(list(ok = TRUE, smiles = smi2, how = "identity(pubchem)"))
  }
  list(ok = FALSE, smiles = NA_character_, how = NA_character_)
}

# 解析 MS2 字符串为 data.frame(mz, rel_int)
# 例： "665.2172(32.8%); 383.1197(100%)"
parse_ms2_spectrum <- function(ms2_str) {
  if (is.null(ms2_str) || length(ms2_str) == 0) return(NULL)
  s <- trimws(as.character(ms2_str[[1]]))
  if (!nzchar(s) || is.na(s)) return(NULL)
  parts <- unlist(strsplit(s, ";", fixed = TRUE), use.names = FALSE)
  if (length(parts) == 0) return(NULL)
  parts <- trimws(parts)
  parts <- parts[nzchar(parts)]
  if (length(parts) == 0) return(NULL)

  mz <- numeric(0)
  ri <- numeric(0)
  for (p in parts) {
    # mz(intensity%)
    m <- regexec("^\\s*([0-9]+(?:\\.[0-9]+)?)\\s*\\(\\s*([0-9]+(?:\\.[0-9]+)?)\\s*%\\s*\\)\\s*$", p)
    g <- regmatches(p, m)[[1]]
    if (length(g) == 3) {
      mz <- c(mz, suppressWarnings(as.numeric(g[[2]])))
      ri <- c(ri, suppressWarnings(as.numeric(g[[3]])))
      next
    }
    # fallback: mz(intensity) without %
    m2 <- regexec("^\\s*([0-9]+(?:\\.[0-9]+)?)\\s*\\(\\s*([0-9]+(?:\\.[0-9]+)?)\\s*\\)\\s*$", p)
    g2 <- regmatches(p, m2)[[1]]
    if (length(g2) == 3) {
      mz <- c(mz, suppressWarnings(as.numeric(g2[[2]])))
      ri <- c(ri, suppressWarnings(as.numeric(g2[[3]])))
    }
  }
  ok <- is.finite(mz) & is.finite(ri)
  mz <- mz[ok]; ri <- ri[ok]
  if (length(mz) == 0) return(NULL)
  o <- order(mz)
  data.frame(mz = mz[o], rel_int = ri[o], stringsAsFactors = FALSE)
}

save_ms2_png <- function(spec_exp, destfile, spec_db = NULL, ms1mz_exp = NA_real_, ms1mz_db = NA_real_, width_px = 360, height_px = 240, y_max = 100) {
  if (is.null(spec_exp) || nrow(spec_exp) == 0) return(FALSE)
  mz_exp <- spec_exp$mz
  ri_exp <- spec_exp$rel_int
  if (length(mz_exp) == 0 || length(ri_exp) == 0) return(FALSE)

  mz_db <- numeric(0)
  ri_db <- numeric(0)
  if (!is.null(spec_db) && is.data.frame(spec_db) && nrow(spec_db) > 0) {
    mz_db <- spec_db$mz
    ri_db <- spec_db$rel_int
  }
  y_max <- suppressWarnings(as.numeric(y_max))
  if (!is.finite(y_max) || is.na(y_max) || y_max <= 0) y_max <- 100

  # 画图时按 y_max 截断，避免大峰把小峰压扁
  ri_exp_plot <- pmin(ri_exp, y_max)
  ri_db_plot <- pmin(ri_db, y_max)

  dir.create(dirname(destfile), showWarnings = FALSE, recursive = TRUE)

  .draw_ms2 <- function() {
    # 透明背景 + 更现代的视觉风格
    op <- par(no.readonly = TRUE)
    on.exit(par(op), add = TRUE)
    par(
      mar = c(2.6, 2.8, 0.4, 0.6),
      mgp = c(2.0, 0.35, 0),
      xaxs = "i",
      yaxs = "i",
      bty = "n",
      bg = "transparent"
    )

    # x 范围同时覆盖实验谱 + 库谱 + precursor
    ms1e <- suppressWarnings(as.numeric(ms1mz_exp))
    ms1d <- suppressWarnings(as.numeric(ms1mz_db))
    mz_all <- c(mz_exp, mz_db, ms1e, ms1d)
    xr <- range(mz_all, na.rm = TRUE)
    xpad <- diff(xr) * 0.10
    if (!is.finite(xpad) || xpad <= 0) xpad <- 0.5
    xlim <- c(xr[[1]] - xpad, xr[[2]] + xpad)

    # mirror plot：实验谱在上，库谱在下（负方向）
    ylim <- if (length(mz_db) > 0 && length(ri_db_plot) > 0) c(-y_max, y_max) else c(0, y_max)

    plot(
      mz_exp, ri_exp_plot,
      type = "n",
      axes = FALSE,
      xlab = "",
      ylab = "",
      xlim = xlim,
      ylim = ylim
    )

    # 0 轴（横坐标轴线）
    segments(x0 = xlim[[1]], y0 = 0, x1 = xlim[[2]], y1 = 0, col = "#111827", lwd = 2)
    # y 轴线（左侧）
    segments(x0 = xlim[[1]], y0 = ylim[[1]], x1 = xlim[[1]], y1 = ylim[[2]], col = "#111827", lwd = 2)

    # 实验谱（上方）
    segments(x0 = mz_exp, y0 = 0, x1 = mz_exp, y1 = ri_exp_plot, col = "#111827", lwd = 2.5)

    # 库谱（下方，反向）
    if (length(mz_db) > 0 && length(ri_db_plot) > 0) {
      segments(x0 = mz_db, y0 = 0, x1 = mz_db, y1 = -ri_db_plot, col = "#2563EB", lwd = 2.5)
    }

    # 文本标注：上方实验谱 / 下方库谱
    txt_x <- xlim[[1]] + 0.02 * diff(xlim)
    text(txt_x, y_max * 0.92, labels = "experimental spectrum", adj = c(0, 0.5), cex = 0.8, col = "#111827", font = 2)
    if (ylim[[1]] < 0) {
      text(txt_x, -y_max * 0.92, labels = "database spectrum", adj = c(0, 0.5), cex = 0.8, col = "#2563EB", font = 2)
    }

    # precursor m/z 标注：红色虚线
    # - 实验 MS1：只画在上半区（0 -> +y_max）
    # - 数据库 MS1：只画在下半区（0 -> -y_max）
    if (is.finite(ms1e)) {
      segments(x0 = ms1e, y0 = 0, x1 = ms1e, y1 = ylim[[2]], col = "#DC2626", lwd = 2, lty = 2)
      # 标注数值（实验 MS1）
      text(
        x = ms1e,
        y = y_max * 0.78,
        labels = paste0("MS1=", sprintf("%.4f", ms1e)),
        adj = c(0.5, 0.5),
        cex = 0.75,
        col = "#DC2626",
        font = 2
      )
    }
    if (is.finite(ms1d) && ylim[[1]] < 0) {
      segments(x0 = ms1d, y0 = 0, x1 = ms1d, y1 = ylim[[1]], col = "#DC2626", lwd = 2, lty = 2)
      # 标注数值（数据库 MS1）
      text(
        x = ms1d,
        y = -y_max * 0.78,
        labels = paste0("MS1=", sprintf("%.4f", ms1d)),
        adj = c(0.5, 0.5),
        cex = 0.75,
        col = "#DC2626",
        font = 2
      )
    }

    axis(1, cex.axis = 0.78, tck = 0, col = "#111827", col.axis = "#111827", lwd = 0, lwd.ticks = 0, font = 2)
    y_ticks <- unique(c(-y_max, -y_max / 2, 0, y_max / 2, y_max))
    y_ticks <- y_ticks[is.finite(y_ticks)]
    y_ticks <- y_ticks[order(y_ticks)]
    # 标签用绝对值（mirror 习惯）：下方不显示负号
    y_labels <- paste0(as.character(abs(y_ticks)), "%")
    axis(2, at = y_ticks, labels = y_labels, cex.axis = 0.78, tck = 0,
         col = "#111827", col.axis = "#111827", lwd = 0, lwd.ticks = 0, las = 1, font = 2)

    mtext("m/z", side = 1, line = 1.35, cex = 0.85, col = "#111827", font = 2)
    mtext("Relative intensity", side = 2, line = 2, cex = 0.85, col = "#111827", font = 2)
  }

  ok <- FALSE
  # 优先 cairo-png：透明背景、抗锯齿更稳（Windows 常见）
  ok <- tryCatch({
    grDevices::png(
      destfile,
      width = as.integer(width_px),
      height = as.integer(height_px),
      bg = "transparent",
      type = "cairo-png"
    )
    on.exit(dev.off(), add = TRUE)
    .draw_ms2()
    TRUE
  }, error = function(e) FALSE)

  if (!ok) {
    ok <- tryCatch({
      grDevices::png(destfile, width = as.integer(width_px), height = as.integer(height_px), bg = "transparent")
      on.exit(dev.off(), add = TRUE)
      .draw_ms2()
      TRUE
    }, error = function(e) FALSE)
  }

  isTRUE(ok) && file.exists(destfile) && file.info(destfile)$size > 0
}

# 将白色（或近白色）背景转换为透明背景。
# CACTUS 返回的 PNG 有时自带透明背景，有时是白底；此函数统一为透明底。
force_transparent_bg <- function(img, thr = 0.95, bg_min = 0.90, bg_tol = 0.10, corner_span = 0.06) {
  if (is.null(img)) return(img)
  d <- dim(img)
  if (is.null(d)) return(img)

  # 统一为 H×W×4 (RGBA)，并确保 alpha 存在
  if (length(d) == 2) {
    h <- d[[1]]; w <- d[[2]]
    v <- as.vector(img)
    img <- array(c(v, v, v), dim = c(h, w, 3))
    d <- dim(img)
  }
  if (length(d) == 3 && d[[3]] == 3) {
    h <- d[[1]]; w <- d[[2]]
    a <- array(1, dim = c(h, w, 1))
    img <- array(c(img, a), dim = c(h, w, 4))
    d <- dim(img)
  }
  if (length(d) != 3 || d[[3]] < 3) return(img)

  h <- d[[1]]; w <- d[[2]]
  if (d[[3]] > 4) {
    img <- img[, , 1:4, drop = FALSE]
    d <- dim(img)
  }
  if (d[[3]] == 3) {
    a <- array(1, dim = c(h, w, 1))
    img <- array(c(img, a), dim = c(h, w, 4))
  }

  # 用四个角估计背景颜色：
  # - 若背景接近白色：用“阈值抠白”
  # - 若背景是深灰/任意纯色：当四角颜色足够一致时，用“与背景色距离”抠背景
  bg4 <- rbind(
    img[1, 1, 1:3],
    img[1, w, 1:3],
    img[h, 1, 1:3],
    img[h, w, 1:3]
  )
  bg <- colMeans(bg4, na.rm = TRUE)
  bg_min2 <- suppressWarnings(as.numeric(bg_min))
  if (!is.finite(bg_min2) || is.na(bg_min2)) bg_min2 <- 0.90
  bg_min2 <- max(min(bg_min2, 0.9999), 0.0)
  if (all(is.finite(bg))) {
    # 1) 背景接近白色：抠白
    if (all(bg > bg_min2)) {
    # 硬阈值抠白：只把“非常接近纯白”的像素设为透明，避免把结构的浅灰/抗锯齿边缘变淡
    thr2 <- max(min(as.numeric(thr), 0.9999), 0.5)
    wh <- pmin(img[, , 1], img[, , 2], img[, , 3])
    mask <- wh >= thr2
    img[, , 4][mask] <- 0
      return(img)
    }

    # 2) 背景非白（常见为深灰）：四角一致性检查，避免角落有字/线时误抠
    cs <- suppressWarnings(as.numeric(corner_span))
    if (!is.finite(cs) || is.na(cs) || cs <= 0) cs <- 0.06
    # 四角颜色到均值背景的最大偏差（RGB 0~1）
    max_dev <- suppressWarnings(max(abs(bg4 - rep(bg, each = 4)), na.rm = TRUE))

    if (is.finite(max_dev) && max_dev <= cs) {
      bt <- suppressWarnings(as.numeric(bg_tol))
      if (!is.finite(bt) || is.na(bt) || bt <= 0) bt <- 0.10
      bt <- min(bt, 1.5)  # RGB 距离上限保护
      # 颜色距离：离背景色足够近 => 认为是背景，设为透明
      dr <- img[, , 1] - bg[[1]]
      dg <- img[, , 2] - bg[[2]]
      db <- img[, , 3] - bg[[3]]
      dist <- sqrt(dr * dr + dg * dg + db * db)
      mask2 <- dist <= bt
      img[, , 4][mask2] <- 0
    }
  }

  img
}

# 让结构线条更“黑/明显”：仅处理非透明像素（alpha>0），背景透明不受影响
# - dark_gamma > 1：RGB 做幂次变换，值变小 => 更黑
# - alpha_gain > 1：提高不透明度，让线条更“实”
enhance_structure_ink <- function(img, dark_gamma = 1.4, alpha_gain = 1.5) {
  if (is.null(img)) return(img)
  d <- dim(img)
  if (is.null(d) || length(d) != 3) return(img)

  # ensure RGBA
  if (d[[3]] == 3) {
    h <- d[[1]]; w <- d[[2]]
    a <- array(1, dim = c(h, w, 1))
    img <- array(c(img, a), dim = c(h, w, 4))
    d <- dim(img)
  }
  if (d[[3]] < 4) return(img)

  g <- suppressWarnings(as.numeric(dark_gamma))
  if (!is.finite(g) || is.na(g) || g <= 0) g <- 1.4
  ag <- suppressWarnings(as.numeric(alpha_gain))
  if (!is.finite(ag) || is.na(ag) || ag <= 0) ag <- 1.5

  a <- img[, , 4]
  mask <- a > 0
  if (!any(mask)) return(img)

  # darken RGB only where ink exists
  for (k in 1:3) {
    ch <- img[, , k]
    ch[mask] <- pmax(pmin(ch[mask], 1), 0) ^ g
    img[, , k] <- ch
  }
  # strengthen alpha only where not fully transparent
  a[mask] <- pmin(1, a[mask] * ag)
  img[, , 4] <- a
  img
}

# 真正“加粗线条”：对 alpha 做 8 邻域膨胀（相当于描边/变粗）
dilate_alpha <- function(a, iter = 1) {
  d <- dim(a)
  if (is.null(d) || length(d) != 2) return(a)
  h <- d[[1]]; w <- d[[2]]
  it <- as.integer(iter)
  if (!is.finite(it) || is.na(it) || it < 1) return(a)

  out <- a
  for (k in seq_len(it)) {
    m <- out
    # 8-neighborhood max
    m[2:h, ] <- pmax(m[2:h, ], out[1:(h - 1), ])
    m[1:(h - 1), ] <- pmax(m[1:(h - 1), ], out[2:h, ])
    m[, 2:w] <- pmax(m[, 2:w], out[, 1:(w - 1)])
    m[, 1:(w - 1)] <- pmax(m[, 1:(w - 1)], out[, 2:w])
    # diagonals
    m[2:h, 2:w] <- pmax(m[2:h, 2:w], out[1:(h - 1), 1:(w - 1)])
    m[2:h, 1:(w - 1)] <- pmax(m[2:h, 1:(w - 1)], out[1:(h - 1), 2:w])
    m[1:(h - 1), 2:w] <- pmax(m[1:(h - 1), 2:w], out[2:h, 1:(w - 1)])
    m[1:(h - 1), 1:(w - 1)] <- pmax(m[1:(h - 1), 1:(w - 1)], out[2:h, 2:w])
    out <- m
  }
  out
}

# ---- 预处理：在打开 PDF 绘图设备前，提前下载/画好所有 PNG 图片 ----
# 这样可以避免在 PDF 设备打开期间频繁切换到 PNG 设备导致的文件锁定/不显示问题
fig_dir <- file.path(out_dir, "figures")
struct_dir <- file.path(fig_dir, "structures")
ms2_dir <- file.path(fig_dir, "ms2")
dir.create(struct_dir, showWarnings = FALSE, recursive = TRUE)
dir.create(ms2_dir, showWarnings = FALSE, recursive = TRUE)

# smiles_resolved：结构图真正使用的 smiles（可能来自原 smiles，也可能从 Identity 解析）
if ("smiles" %in% names(top_tbl)) {
  top_tbl[, smiles_resolved := as.character(smiles)]
} else {
  top_tbl[, smiles_resolved := NA_character_]
}
top_tbl[, structure_how := NA_character_]

# 匹配数据库中的MS2
if (!("db_ms2" %in% names(top_tbl))) top_tbl[, db_ms2 := NA_character_]
if (!("db_ms2_similarity" %in% names(top_tbl))) top_tbl[, db_ms2_similarity := NA_real_]
if (!("db_MS1mz_exact" %in% names(top_tbl))) top_tbl[, db_MS1mz_exact := NA_real_]

for (j in seq_len(nrow(top_tbl))) {
  # 兼容：优先用 smiles_resolved（更可靠），否则回退 smiles
  smi_j <- if ("smiles_resolved" %in% names(top_tbl)) top_tbl$smiles_resolved[[j]] else (if ("smiles" %in% names(top_tbl)) top_tbl$smiles[[j]] else NA_character_)
  name_j <- top_tbl$name[[j]]

  # db_ms2 可能为空（未提供 --database 或读取失败）
  if (is.null(db_ms2) || nrow(db_ms2) == 0) {
    top_tbl$db_ms2[[j]] <- NA_character_
    top_tbl$db_ms2_similarity[[j]] <- NA_real_
    top_tbl$db_MS1mz_exact[[j]] <- NA_real_
    next
  }

  # 候选筛选（尽量不用管道，避免 data.table/dplyr 混用问题）
  search_j <- db_ms2
  if ("Compound" %in% names(search_j)) {
    search_j <- search_j[as.character(search_j[["Compound"]]) == as.character(name_j), , drop = FALSE]
  }
  if ("Smile" %in% names(search_j) && !is.na(smi_j) && nzchar(trimws(as.character(smi_j)))) {
    search_j <- search_j[as.character(search_j[["Smile"]]) == as.character(smi_j), , drop = FALSE]
  }

  if (is.null(search_j) || nrow(search_j) == 0) {
    top_tbl$db_ms2[[j]] <- NA_character_
    top_tbl$db_ms2_similarity[[j]] <- NA_real_
    top_tbl$db_MS1mz_exact[[j]] <- NA_real_
    next
  }

  # 逐候选计算相似度，取最大者
  similarity_result <- rep(NA_real_, nrow(search_j))
  for (jj in seq_len(nrow(search_j))) {
    similarity_result[[jj]] <- tryCatch(
      cosine_similarity_calc(
        search_j$`MS1mz(exact)`[[jj]],
        search_j$MS2[[jj]],
        top_tbl$MS1mz[[j]],
        top_tbl$ms2[[j]],
        ppm = 15
      ),
      error = function(e) NA_real_
    )
  }

  if (all(!is.finite(similarity_result))) {
    top_tbl$db_ms2[[j]] <- NA_character_
    top_tbl$db_ms2_similarity[[j]] <- NA_real_
    top_tbl$db_MS1mz_exact[[j]] <- NA_real_
    next
  }
  best_idx <- which.max(ifelse(is.finite(similarity_result), similarity_result, -Inf))
  top_tbl$db_ms2[[j]] <- as.character(search_j$MS2[[best_idx]])
  top_tbl$db_ms2_similarity[[j]] <- as.numeric(similarity_result[[best_idx]])
  top_tbl$db_MS1mz_exact[[j]] <- suppressWarnings(as.numeric(search_j$`MS1mz(exact)`[[best_idx]]))
}

for (ii in seq_len(nrow(top_tbl))) {
  # 1. 结构图
    fn <- paste0("rank", top_tbl$rank[[ii]], "_", safe_filename(top_tbl$name[[ii]]), ".png")
    png_path <- file.path(struct_dir, fn)
    if (!file.exists(png_path) || file.info(png_path)$size <= 0) {
    res <- ensure_structure_png(
      name = top_tbl$name[[ii]],
      smiles = top_tbl$smiles_resolved[[ii]],
      destfile = png_path,
      width = 220,
      height = 220
    )
    if (isTRUE(res$ok)) {
      top_tbl$smiles_resolved[[ii]] <- res$smiles
      top_tbl$structure_how[[ii]] <- res$how
    }
  }
  # 2. MS2 PNG
  if ("ms2" %in% names(top_tbl)) {
    spec_exp <- parse_ms2_spectrum(top_tbl$ms2[[ii]])
    db_ms2 <- parse_ms2_spectrum(top_tbl$db_ms2[[ii]])
    if (!is.null(spec_exp) && nrow(spec_exp) > 0 && (!is.null(db_ms2) && nrow(db_ms2) > 0)) {
      ms2_fn <- paste0("rank", top_tbl$rank[[ii]], "_", safe_filename(top_tbl$name[[ii]]), ".png")
      ms2_path <- file.path(ms2_dir, ms2_fn)
      if (!file.exists(ms2_path) || file.info(ms2_path)$size <= 0) {
        save_ms2_png(
          spec_exp,
          ms2_path,
          spec_db = db_ms2,
          ms1mz_exp = top_tbl$MS1mz[[ii]],
          ms1mz_db = top_tbl$db_MS1mz_exact[[ii]],
          width_px = 400,
          height_px = 250,
          y_max = 100
        )
      }
    }
  }
}

# 画图（输出到 qual_result 目录，便于与其它结果放在一起）
chr_out_dir <- file.path(out_dir, "qual_result")
dir.create(chr_out_dir, showWarnings = FALSE, recursive = TRUE)

# 导出 TopN：实验 MS2 与库匹配 MS2（UTF-8 BOM，便于 Excel 打开）
out_csv <- data.table::copy(top_tbl)
out_csv[, Category := opt$category]
if (!("ms2" %in% names(out_csv))) {
  out_csv[, ms2 := NA_character_]
}
if (!("MS2_similarity_score" %in% names(out_csv))) {
  out_csv[, MS2_similarity_score := NA_real_]
}
if (!("smiles_resolved" %in% names(out_csv))) {
  out_csv[, smiles_resolved := NA_character_]
}
if (!("structure_how" %in% names(out_csv))) {
  out_csv[, structure_how := NA_character_]
}
want_cols <- c(
  "Category", "rank", "name", "MS1mz", "rt_apex_min", "max_intensity",
  "MS2_similarity_score", "smiles_resolved", "structure_how",
  "ms2", "db_ms2", "db_ms2_similarity", "db_MS1mz_exact"
)
want_cols <- want_cols[want_cols %in% names(out_csv)]
out_csv <- out_csv[, ..want_cols]
if ("name" %in% names(out_csv)) data.table::setnames(out_csv, "name", "Identity")
if ("ms2" %in% names(out_csv)) data.table::setnames(out_csv, "ms2", "MS2_experimental")
if ("db_ms2" %in% names(out_csv)) data.table::setnames(out_csv, "db_ms2", "MS2_database_matched")
if ("db_ms2_similarity" %in% names(out_csv)) {
  data.table::setnames(out_csv, "db_ms2_similarity", "cosine_similarity_exp_vs_db")
}
if ("db_MS1mz_exact" %in% names(out_csv)) {
  data.table::setnames(out_csv, "db_MS1mz_exact", "database_MS1mz_exact")
}
csv_path <- file.path(chr_out_dir, paste0("category_top_", safe_cat, "_ms2_pairs.csv"))
tryCatch(
  data.table::fwrite(out_csv, csv_path, bom = TRUE, na = ""),
  error = function(e) message("Category analysis warning: failed to write the MS2 pair table: ", conditionMessage(e))
)
if (file.exists(csv_path) && file.info(csv_path)$size > 0) {
  message("OK: wrote category TopN MS2 pair table: ", csv_path)
}

pdf(
  file.path(chr_out_dir, paste0("chr_sum_", safe_cat, ".pdf")),
  # 该 PDF 内会追加 “TopN 单独页（名称+结构+MS2）”，高度稍增便于排版
  width = 8, height = 5.6
)
old_par <- par(no.readonly = TRUE)
on.exit({ par(old_par) }, add = TRUE)
par(mar = c(5, 5, 4, 2) + 0.1, xaxs = "i", yaxs = "i")

ylim_top <- max(int_sum, na.rm = TRUE) * 1.18
xmin <- suppressWarnings(min(rt_grid_min, na.rm = TRUE))
xmax <- suppressWarnings(max(rt_grid_min, na.rm = TRUE))
# 以分钟为单位：左右各留 0.2 min 缓冲
xlim_use <- c(xmin - 0.2, xmax + 0.2)

plot(
  chr_sum,
  main = paste0("Summed EIC - ", opt$category),
  xlab = "Retention time (min)",
  ylab = "Intensity",
  col = "#1f77b4",
  lwd = 0.7,
  ylim = c(0, ylim_top),
  xlim = xlim_use
)
grid(col = "grey90", lty = 1)

sum_y_at <- approx(x = rt_grid_min, y = int_sum, xout = top_tbl$rt_apex_min, rule = 2)$y
points(top_tbl$rt_apex_min, sum_y_at, pch = 19, col = "black", cex = 0.5)

# 化合物名称：水平 + 黑色
label_cex <- 0.7
label_y <- pmin(sum_y_at + 0.03 * max(int_sum, na.rm = TRUE), ylim_top)

# ---- 主图：只画 EIC 汇总图 + TopN 名称标注（不嵌入结构/MS2）----
repel_y_simple <- function(y, y_min, y_max, gap) {
  n <- length(y)
  if (n == 0) return(numeric(0))
  ord <- order(y, na.last = TRUE)
  yy <- y[ord]
  yy[!is.finite(yy)] <- (y_min + y_max) / 2
  out <- yy
  prev <- y_min
  for (k in seq_len(n)) {
    out[[k]] <- max(min(yy[[k]], y_max), prev + gap)
    prev <- out[[k]]
  }
  # 若超出上边界：整体下移
  overflow <- max(out, na.rm = TRUE) - y_max
  if (is.finite(overflow) && overflow > 0) out <- out - overflow
  ans <- numeric(n)
  ans[ord] <- out
  ans
}

label_gap <- 0.03 * ylim_top
label_y2 <- repel_y_simple(label_y, y_min = 0, y_max = ylim_top, gap = label_gap)
for (ii in seq_len(nrow(top_tbl))) {
    tryCatch({
      text(
      x = top_tbl$rt_apex_min[[ii]],
      y = label_y2[[ii]],
      labels = paste0("Top", top_tbl$rank[[ii]]),
        cex = label_cex,
        col = "black",
      adj = c(0.5, 0.5),
        xpd = NA
      )
    }, error = function(e) NULL)
}

# ---- 续页：TopN 每个化合物一页（名称 + 结构 + MS2）----
for (ii in seq_len(nrow(top_tbl))) {
  # 新的一页
  par(mar = c(0.8, 0.8, 1.2, 0.8), xaxs = "i", yaxs = "i")
  plot.new()
  plot.window(xlim = c(0, 1), ylim = c(0, 1))
  rect(0, 0, 1, 1, col = "white", border = NA)

  # 布局参数：给 header（标题+RT）与图区域之间留更大空隙
  panel_y_top <- 0.80
  panel_y_bot <- 0.08

  # 标题（名称）
  title_txt <- paste0("Top", top_tbl$rank[[ii]], ": ", top_tbl$name[[ii]])
  # 标题自动缩放：避免超出页面边界（保持一行显示）
  title_cex_base <- 1.05
  title_cex_min <- 0.55
  x_left <- 0.02
  x_right <- 0.98
  # plot region width in inches
  pin <- par("pin")
  plot_w_in <- if (!is.null(pin) && length(pin) >= 1 && is.finite(pin[[1]])) pin[[1]] else 6
  avail_in <- plot_w_in * max(0.05, (x_right - x_left))
  w_in <- tryCatch(strwidth(title_txt, units = "inches", cex = title_cex_base, font = 2), error = function(e) NA_real_)
  title_cex <- title_cex_base
  if (is.finite(w_in) && w_in > 0 && is.finite(avail_in) && avail_in > 0 && w_in > avail_in) {
    title_cex <- max(title_cex_min, title_cex_base * (avail_in / w_in))
  }
  text(x_left, 0.97, labels = title_txt, adj = c(0, 1), cex = title_cex, font = 2, col = "#111827")

  # 可选：补充 RT / max intensity
  info_txt <- paste0("RT = ", sprintf("%.2f", as.numeric(top_tbl$rt_apex_min[[ii]])), " min;  Max intensity = ", format(top_tbl$max_intensity[[ii]], scientific = TRUE, digits = 3))
  text(0.02, 0.90, labels = info_txt, adj = c(0, 1), cex = 0.8, col = "#374151")

  # 左：结构；右：MS2
  fn <- paste0("rank", top_tbl$rank[[ii]], "_", safe_filename(top_tbl$name[[ii]]), ".png")
  png_path <- file.path(struct_dir, fn)
  ms2_path <- file.path(ms2_dir, fn)

  # 结构图区域
  rect(0.04, panel_y_bot, 0.48, panel_y_top, col = "white", border = "#E5E7EB")
  text(0.04, panel_y_top + 0.02, labels = "Structure", adj = c(0, 0), cex = 0.9, font = 2, col = "#111827")
  if (file.exists(png_path) && is.finite(file.info(png_path)$size) && file.info(png_path)$size > 0) {
    img <- tryCatch(png::readPNG(png_path), error = function(e) NULL)
    if (!is.null(img)) {
      img <- force_transparent_bg(img, thr = 0.9, bg_min = 0.8, bg_tol = 0.14, corner_span = 0.08)
      rasterImage(img, 0.06, panel_y_bot + 0.04, 0.46, panel_y_top - 0.04, interpolate = FALSE)
    } else {
      text(0.26, 0.47, labels = "Structure image\nunavailable", cex = 0.85, col = "#6B7280")
    }
  } else {
    text(0.26, 0.47, labels = "Structure image\nunavailable", cex = 0.85, col = "#6B7280")
  }

  # MS2 图区域
  rect(0.52, panel_y_bot, 0.96, panel_y_top, col = "white", border = "#E5E7EB")
  text(0.52, panel_y_top + 0.02, labels = "MS2", adj = c(0, 0), cex = 0.9, font = 2, col = "#111827")
      if (file.exists(ms2_path) && is.finite(file.info(ms2_path)$size) && file.info(ms2_path)$size > 0) {
        ms2_img <- tryCatch(png::readPNG(ms2_path), error = function(e) NULL)
        if (!is.null(ms2_img)) {
      # MS2 图：保持宽度不变，仅降低高度（垂直方向收窄并居中）
      ms2_h_frac <- 0.62  # 0~1，越小越矮
      y1_full <- panel_y_bot + 0.04
      y2_full <- panel_y_top - 0.04
      y_mid <- (y1_full + y2_full) / 2
      y_h <- (y2_full - y1_full) * ms2_h_frac
      y1 <- y_mid - y_h / 2
      y2 <- y_mid + y_h / 2
      rasterImage(ms2_img, 0.54, y1, 0.94, y2, interpolate = FALSE)
    } else {
      text(0.74, 0.47, labels = "MS2 image\nunavailable", cex = 0.85, col = "#6B7280")
  }
  } else {
    text(0.74, 0.47, labels = "MS2 image\nunavailable", cex = 0.85, col = "#6B7280")
  }
}
dev.off()

cat("OK: wrote chr_sum_<category>.pdf \n")
cat("OK: MS2 pair table (TopN experimental vs matched library): ", csv_path, "\n", sep = "")