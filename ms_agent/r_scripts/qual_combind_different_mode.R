#!/usr/bin/env Rscript
#
# POS/NEG 定性结果合并。参数与 Agent 一致：
#   --directory  可选，先 setwd 到此路径（项目根或 out 根，便于解析相对路径）
#   --out        输出目录（合并表、报告等写入此处）
#   --POSqual / --NEGqual  输入表路径

suppressWarnings(suppressMessages({
  library(optparse)
  library(dplyr)
  library(data.table)
}))

option_list <- list(
  make_option(c("--directory"), type="character", default="", help="Optional working directory; leave empty to keep the current directory"),
  make_option(c("--POSqual"), type="character", default=NULL, help="Input positive-ion qualitative identification table (csv/tsv)"),
  make_option(c("--NEGqual"), type="character", default=NULL, help="Input negative-ion qualitative identification table (csv/tsv)"),
  make_option(c("--out"), type="character", default="out", help="Output directory")
)
opt <- parse_args(OptionParser(option_list=option_list))

if (nzchar(opt$directory)) {setwd(opt$directory)}
if (is.null(opt$POSqual)) stop("--POSqual is required (positive-ion qualitative identification table)")
if (!file.exists(opt$POSqual)) stop(paste("POSqual file not found:", opt$POSqual))
if (is.null(opt$NEGqual)) stop("--NEGqual is required (negative-ion qualitative identification table)")
if (!file.exists(opt$NEGqual)) stop(paste("NEGqual file not found:", opt$NEGqual))

out_dir <- opt$out
dir.create(out_dir, showWarnings = FALSE, recursive = TRUE)

safe_nzchar <- function(x) {
  !is.null(x) && length(x) > 0 && nzchar(x)
}

base_dir <- if (safe_nzchar(opt$directory)) opt$directory else getwd()

POS_qual <- fread(opt$POSqual) %>% filter(Confidence == "Level I") %>% filter(MS2_similarity_score > 0.9)
NEG_qual <- fread(opt$NEGqual) %>% filter(Confidence == "Level I") %>% filter(MS2_similarity_score > 0.9)

POS_qual[, id := .I]
NEG_qual[, id := .I]

setnames(POS_qual, setdiff(names(POS_qual), "RT"),
         paste0("POS_", setdiff(names(POS_qual), "RT")))
setnames(NEG_qual, setdiff(names(NEG_qual), "RT"),
         paste0("NEG_", setdiff(names(NEG_qual), "RT")))

POS_qual[, `:=`(RT_start = RT - 0.2, RT_end   = RT + 0.2)]
NEG_qual[, `:=`(RT_start = RT - 0.2, RT_end   = RT + 0.2)]

setkey(POS_qual, RT_start, RT_end)
setkey(NEG_qual, RT_start, RT_end)

rt_match <- foverlaps(
  POS_qual,
  NEG_qual,
  by.x = c("RT_start", "RT_end"),
  by.y = c("RT_start", "RT_end"),
  type = "any",
  nomatch = NA
)

#matched <- rt_match[
#  !is.na(NEG_Identity) & !is.na(POS_Identity) &
#  abs(as.numeric(POS_Identity_Mass) - as.numeric(NEG_Identity_Mass)) < 0.01
#]

matched_raw <- rt_match[
  !is.na(NEG_Identity) & !is.na(POS_Identity) &
    (POS_Identity == NEG_Identity | POS_Smiles == NEG_Smiles)
]

matched <- matched_raw %>% select(-NEG_id, -RT_start, -RT_end, -i.RT, -POS_id, -i.RT_start, -i.RT_end)

pos_only <- POS_qual[!POS_id %in% matched_raw$POS_id] %>% select(-POS_id, -RT_start, -RT_end)
neg_only <- NEG_qual[!NEG_id %in% matched_raw$NEG_id] %>% select(-NEG_id, -RT_start, -RT_end)

NEG_qual_col <- setdiff(names(NEG_qual), c("RT", "NEG_id", "RT_start", "RT_end"))
pos_only[, (NEG_qual_col) := NA]
POS_qual_col <- setdiff(names(POS_qual), c("RT", "POS_id", "RT_start", "RT_end"))
neg_only[, (POS_qual_col) := NA]

final_wide <- rbindlist(
  list(matched, pos_only, neg_only),
  fill = TRUE
)
dedup_cols <- c("RT", "NEG_Identity", "POS_Identity")
if (all(dedup_cols %in% names(final_wide))) {
  final_wide <- unique(final_wide, by = dedup_cols)
}

# RT 只保留正离子 RT
#setorder(final_wide, RT)
fwrite(final_wide, paste(out_dir, "/combined_result.csv", sep = ""))

cat("OK: wrote qual combined result\n")