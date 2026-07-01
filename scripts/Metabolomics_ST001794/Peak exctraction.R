library(xcms)
library(MsExperiment)
library(Spectra)
library(tidyverse)
library(readxl)
library(glue)
library(data.table)

ppm_judge <- function(numeric1, numeric2, ppm = 10){
  return(abs(numeric2 - numeric1) < abs(numeric1 * ppm * 1e-6))
}

MS2_Isotope_refine <- function(MS2_df, delta_isotope, Isotope_refine_ppm = 10){
  MS2_df$keep = TRUE
  for (j in 1:nrow(MS2_df)){
    MS2_mz_j <- MS2_df$MS2mz_all[j]
    MS2_mz_j_Isotope1 <- MS2_mz_j + delta_isotope
    MS2_mz_j_Isotope2 <- MS2_mz_j + 2*delta_isotope
    MS2_mz_j_Isotope3 <- MS2_mz_j + 3*delta_isotope
    MS2_mz_j_Isotope1_logic <- MS2_mz_j_Isotope1 %>% ppm_judge(numeric2 = MS2_df$MS2mz_all, ppm = Isotope_refine_ppm)
    if(sum(MS2_mz_j_Isotope1_logic) > 0){
      MS2_mz_j_Isotope2_logic <- MS2_mz_j_Isotope2 %>% ppm_judge(numeric2 = MS2_df$MS2mz_all, ppm = Isotope_refine_ppm)
      if(sum(MS2_mz_j_Isotope2_logic) > 0){
        MS2_mz_j_Isotope3_logic <- MS2_mz_j_Isotope3 %>% ppm_judge(numeric2 = MS2_df$MS2mz_all, ppm = Isotope_refine_ppm)
        if(sum(MS2_mz_j_Isotope3_logic) > 0){
          MS2_mz_j_Isotope_logic <- MS2_mz_j_Isotope1_logic | MS2_mz_j_Isotope2_logic | MS2_mz_j_Isotope3_logic
          MS2_mz_j_Isotope_logic[j] <- TRUE
          MS2_df[MS2_mz_j_Isotope_logic,] <- Isotope_process_MS2(MS2_df[MS2_mz_j_Isotope_logic,])
        }else{
          MS2_mz_j_Isotope_logic <- MS2_mz_j_Isotope1_logic | MS2_mz_j_Isotope2_logic
          MS2_mz_j_Isotope_logic[j] <- TRUE
          MS2_df[MS2_mz_j_Isotope_logic,] <- Isotope_process_MS2(MS2_df[MS2_mz_j_Isotope_logic,])
        }
      }else{
        MS2_mz_j_Isotope_logic <- MS2_mz_j_Isotope1_logic
        MS2_mz_j_Isotope_logic[j] <- TRUE
        MS2_df[MS2_mz_j_Isotope_logic,] <- Isotope_process_MS2(MS2_df[MS2_mz_j_Isotope_logic,])
      }
    }
  }
  MS2_df <- MS2_df %>% filter(keep == TRUE) %>% select(-keep)
  return(MS2_df)
}

Isotope_process_MS2 <- function(df){
  if(nrow(df) == 2){
    df$rowindex <- 1:nrow(df)
    df <- df %>% arrange(MS2mz_all)
    if(df$MS2intensity_all[1] > df$MS2intensity_all[2]){
      df$keep[2] <- FALSE
    }
    df <- df %>% arrange(rowindex) %>% select(-rowindex) 
  }
  if(nrow(df) == 3){
    df$rowindex <- 1:nrow(df)
    df <- df %>% arrange(MS2mz_all)
    if(df$MS2intensity_all[1] > df$MS2intensity_all[2]){
      df$keep[2] <- FALSE
      if(df$MS2intensity_all[2] > df$MS2intensity_all[3]){
        df$keep[3] <- FALSE
      }
    }
    df <- df %>% arrange(rowindex) %>% select(-rowindex)
  }
  if(nrow(df) == 4){
    df$rowindex <- 1:nrow(df)
    df <- df %>% arrange(MS2mz_all)
    if(df$MS2intensity_all[1] > df$MS2intensity_all[2]){
      df$keep[2] <- FALSE
      if(df$MS2intensity_all[2] > df$MS2intensity_all[3]){
        df$keep[3] <- FALSE
        if(df$MS2intensity_all[3] > df$MS2intensity_all[4]){
          df$keep[4] <- FALSE
        }
      }
    }
    df <- df %>% arrange(rowindex) %>% select(-rowindex)    
  }
  return(df)
}

args <- commandArgs(trailingOnly = FALSE)
file_arg <- grep("^--file=", args, value = TRUE)
if (length(file_arg) > 0) {
  script_dir <- dirname(normalizePath(sub("^--file=", "", file_arg[1])))
} else {
  script_dir <- getwd()
}
setwd(file.path(script_dir, "data"))
dat <- read_xlsx("41592_2021_1331_MOESM4_ESM.xlsx",sheet = 2)

# 正离子模式
dat_POS <- dat %>% filter(grepl("HILIC\\+", dat$`Spec Name`))
# 初始化空的list用于存储每个文件的结果
result_list <- list()

# 循环处理01-20共20个文件
for (file_num in 1:20) {
  # 构造文件名
  file_name <- sprintf("./ST001794_GItubeData/GItube_RawData_HILICpos_Sa_%02d.mzML", file_num)
  # 打印进度信息
  cat("正在处理文件:", file_name, "\n")
  # 读取当前文件的DDA数据
  dda_data <- readMsExperiment(file_name)
  RT2 <- dda_data %>% 
    Spectra::filterMsLevel(2) %>% 
    .@spectra %>% 
    .@backend %>% 
    .@spectraData %>% 
    .@listData %>% 
    .$rtime
  pmz <- dda_data[1] %>% 
    spectra() %>% 
    Spectra::filterMsLevel(2) %>% 
    precursorMz()
  mz2 <- Spectra::mz(dda_data[1] %>% 
                       spectra() %>% 
                       Spectra::filterMsLevel(2))
  intensity2 <- Spectra::intensity(dda_data[1] %>% 
                                     spectra() %>% 
                                     Spectra::filterMsLevel(2))
  
  # 初始化当前文件的结果tibble
  result_POS <- tibble(Compound = character(), 
                       SMILES = character(), 
                       RT = numeric(), 
                       MS1mz = numeric(), 
                       MS2 = character())
  
  # 对当前文件中的每个化合物进行分析
  for (i in 1:nrow(dat_POS)) {
    Compound_i <- as.character(dat_POS$`Compound name`[i])
    SMILEs_i <- as.character(dat_POS$SMILES[i])
    RTi <- dat_POS$`Retention Time`[i]
    MS1mzi <- dat_POS$`Precursor m/z`[i]
    
    judge1 <- abs(RTi * 60 - RT2) < 20
    judge2 <- ppm_judge(MS1mzi, pmz, ppm = 200)
    MS2_Index_i <- which(judge1 & judge2)
    
    if(length(MS2_Index_i) == 0){
      next
    } else if(length(MS2_Index_i) > 1){
      distances <- abs(RT2[MS2_Index_i] - RTi * 60)
      MS2_Index <- MS2_Index_i[which.min(distances)]
    } else {
      MS2_Index <- MS2_Index_i[1]
    }
    
    MS1_MS2_all <- tibble(MS1mz = pmz[MS2_Index],
                          MS2mz_all = mz2[MS2_Index] %>% unlist, 
                          MS2intensity_all = intensity2[MS2_Index] %>% unlist)
    
    # 二级信号过滤
    MS1_MS2_all <- MS1_MS2_all %>% 
      dplyr::filter(MS2mz_all >= 0.2 * MS1mz & MS2mz_all < (floor(MS1mz) - 14))
    
    # 去除同位素
    delta_isotopes <- c(1.00335, 1.00335/2, 1.00335/3)
    if(nrow(MS1_MS2_all) > 0){
      MS1_MS2_all$label <- seq(1, nrow(MS1_MS2_all), 1)
      MS2_Isotope_refined <- list()
      label_list <- list()
      
      for(j in 1:length(delta_isotopes)){
        MS2_Isotope_refined[[j]] <- MS2_Isotope_refine(MS1_MS2_all, delta_isotopes[j], 15)
        label_list[[j]] <- MS2_Isotope_refined[[j]]$label
      }
      
      label_unique <- Reduce(intersect, label_list)
      MS1_MS2_all <- MS1_MS2_all %>% dplyr::filter(label %in% label_unique)
      MS1_MS2_all <- MS1_MS2_all %>% dplyr::select(-label)
      
      ms2_intensity_max <- max(MS1_MS2_all$MS2intensity_all, na.rm = TRUE)
      MS1_MS2_all <- MS1_MS2_all %>% 
        dplyr::mutate(MS2intensity_all = MS2intensity_all / ms2_intensity_max * 100)
      MS1_MS2_all <- MS1_MS2_all %>% slice_max(MS2intensity_all, n = 10)
      MS1_MS2_all <- MS1_MS2_all %>% arrange(desc(MS2mz_all))    
      MS1_MS2_all <- MS1_MS2_all %>% 
        dplyr::mutate(MS2mz_all = sprintf("%.4f", round(MS2mz_all, 4)), 
                      MS2intensity_all = round(MS2intensity_all, 1))
      
      ms2_vec <- MS1_MS2_all %>% 
        dplyr::mutate(vec = glue("{MS2mz_all}({MS2intensity_all}%)")) %>% 
        pull(vec) %>% 
        paste(collapse = "; ")
      
      result_POS <- bind_rows(result_POS, 
                              tibble(Compound = Compound_i, 
                                     SMILES = SMILEs_i, 
                                     RT = RTi, 
                                     MS1mz = MS1mzi, 
                                     MS2 = ms2_vec))
    }
  }
  
  # 将当前文件的结果存入list，使用文件名作为键名
  result_list[[sprintf("file_%02d", file_num)]] <- result_POS
}

combined_results <- result_list %>%
  bind_rows(.id = "Source_File") %>%  # 先合并所有结果，并标记来源文件
  distinct(Compound, .keep_all = TRUE)  # 按Compound去重，保留第一次出现

# 查看合并后的结果
combined_results
fwrite(combined_results, "data_combined+.csv", bom = TRUE)



# 负离子模式
dat_NEG <- dat %>% filter(grepl("HILIC\\-", dat$`Spec Name`))
# 初始化空的list用于存储每个文件的结果
result_list <- list()

# 循环处理01-20共20个文件
for (file_num in 1:20) {
  # 构造文件名
  file_name <- sprintf("./ST001794_GItubeData/GItube_RawData_HILICneg_Sa_%02d.mzML", file_num)
  # 打印进度信息
  cat("正在处理文件:", file_name, "\n")
  # 读取当前文件的DDA数据
  dda_data <- readMsExperiment(file_name)
  RT2 <- dda_data %>% 
    Spectra::filterMsLevel(2) %>% 
    .@spectra %>% 
    .@backend %>% 
    .@spectraData %>% 
    .@listData %>% 
    .$rtime
  pmz <- dda_data[1] %>% 
    spectra() %>% 
    Spectra::filterMsLevel(2) %>% 
    precursorMz()
  mz2 <- Spectra::mz(dda_data[1] %>% 
                       spectra() %>% 
                       Spectra::filterMsLevel(2))
  intensity2 <- Spectra::intensity(dda_data[1] %>% 
                                     spectra() %>% 
                                     Spectra::filterMsLevel(2))
  
  # 初始化当前文件的结果tibble
  result_NEG <- tibble(Compound = character(), 
                       SMILES = character(), 
                       RT = numeric(), 
                       MS1mz = numeric(), 
                       MS2 = character())
  
  # 对当前文件中的每个化合物进行分析
  for (i in 1:nrow(dat_NEG)) {
    Compound_i <- as.character(dat_NEG$`Compound name`[i])
    SMILEs_i <- as.character(dat_NEG$SMILES[i])
    RTi <- dat_NEG$`Retention Time`[i]
    MS1mzi <- dat_NEG$`Precursor m/z`[i]
    
    judge1 <- abs(RTi * 60 - RT2) < 20
    judge2 <- ppm_judge(MS1mzi, pmz, ppm = 100)
    MS2_Index_i <- which(judge1 & judge2)
    
    if(length(MS2_Index_i) == 0){
      next
    } else if(length(MS2_Index_i) > 1){
      distances <- abs(RT2[MS2_Index_i] - RTi * 60)
      MS2_Index <- MS2_Index_i[which.min(distances)]
    } else {
      MS2_Index <- MS2_Index_i[1]
    }
    
    MS1_MS2_all <- tibble(MS1mz = pmz[MS2_Index],
                          MS2mz_all = mz2[MS2_Index] %>% unlist, 
                          MS2intensity_all = intensity2[MS2_Index] %>% unlist)
    
    # 二级信号过滤
    MS1_MS2_all <- MS1_MS2_all %>% 
      dplyr::filter(MS2mz_all >= 0.2 * MS1mz & MS2mz_all < (floor(MS1mz) - 14))
    
    # 去除同位素
    delta_isotopes <- c(1.00335, 1.00335/2, 1.00335/3)
    if(nrow(MS1_MS2_all) > 0){
      MS1_MS2_all$label <- seq(1, nrow(MS1_MS2_all), 1)
      MS2_Isotope_refined <- list()
      label_list <- list()
      
      for(j in 1:length(delta_isotopes)){
        MS2_Isotope_refined[[j]] <- MS2_Isotope_refine(MS1_MS2_all, delta_isotopes[j], 15)
        label_list[[j]] <- MS2_Isotope_refined[[j]]$label
      }
      
      label_unique <- Reduce(intersect, label_list)
      MS1_MS2_all <- MS1_MS2_all %>% dplyr::filter(label %in% label_unique)
      MS1_MS2_all <- MS1_MS2_all %>% dplyr::select(-label)
      
      ms2_intensity_max <- max(MS1_MS2_all$MS2intensity_all, na.rm = TRUE)
      MS1_MS2_all <- MS1_MS2_all %>% 
        dplyr::mutate(MS2intensity_all = MS2intensity_all / ms2_intensity_max * 100)
      MS1_MS2_all <- MS1_MS2_all %>% slice_max(MS2intensity_all, n = 10)
      MS1_MS2_all <- MS1_MS2_all %>% arrange(desc(MS2mz_all))    
      MS1_MS2_all <- MS1_MS2_all %>% 
        dplyr::mutate(MS2mz_all = sprintf("%.4f", round(MS2mz_all, 4)), 
                      MS2intensity_all = round(MS2intensity_all, 1))
      
      ms2_vec <- MS1_MS2_all %>% 
        dplyr::mutate(vec = glue("{MS2mz_all}({MS2intensity_all}%)")) %>% 
        pull(vec) %>% 
        paste(collapse = "; ")
      
      result_NEG <- bind_rows(result_NEG, 
                              tibble(Compound = Compound_i, 
                                     SMILES = SMILEs_i, 
                                     RT = RTi, 
                                     MS1mz = MS1mzi, 
                                     MS2 = ms2_vec))
    }
  }
  
  # 将当前文件的结果存入list，使用文件名作为键名
  result_list[[sprintf("file_%02d", file_num)]] <- result_NEG
}

combined_results <- result_list %>%
  bind_rows(.id = "Source_File") %>%  # 先合并所有结果，并标记来源文件
  distinct(Compound, .keep_all = TRUE)  # 按Compound去重，保留第一次出现

# 查看合并后的结果
combined_results
fwrite(combined_results, "data_combined-.csv", bom = TRUE)
