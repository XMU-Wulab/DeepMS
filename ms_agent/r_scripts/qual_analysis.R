#!/usr/bin/env Rscript
#
# 定性库比对：不依赖 MDRB / DeepMDRB；谱相似度（adjusted / cosine）与 ppm 判断内联于本脚本。
# ms2_annotation_pipeline 当前仅实现 Level I（direct matching）。
#
# Agent：--out 一般为 .../qual_result；--directory 为工作目录。
# 定性全流程：本脚本内 R 计算余弦 + 矫正余弦；若加 --matchms，再由 R 调 Python
# 写 Spec2Vec / MS2DeepScore 结果；模型固定放在 <项目根>/ms_agent/model/。

suppressWarnings(suppressMessages({
  library(optparse)
  library(dplyr)
  library(data.table)
  library(progressr)
  library(future)
  library(future.apply)
  library(stringr)
  library(purrr)
  library(tibble)
}))

# ---- 内联：ppm 判断、MS2 字符串解析、adjusted / plain cosine 相似度 ----

ppm_judge <- function(numeric1, numeric2, ppm = 10) {
  abs(numeric2 - numeric1) < abs(numeric1 * ppm * 1e-6)
}

ms2_string_to_tibble <- function(string) {
  string_split <- stringr::str_split(string, ";\\s*")[[1]]
  ms2_mz <- stringr::str_extract(string_split, "\\d+\\.\\d+") %>% as.numeric()
  ms2_intensity <- stringr::str_extract(string_split, "\\(([^)]+)\\)") %>%
    stringr::str_remove_all("[()%]") %>%
    as.numeric()
  tibble::tibble(ms2_mz = ms2_mz, ms2_intensity = ms2_intensity)
}

cosine_similarity <- function(a_paired, b_paired, a_nopair, b_nopair) {
  dot_product <- sum(a_paired * b_paired)
  norm_a <- sqrt(sum(a_paired^2) + sum(a_nopair^2))
  norm_b <- sqrt(sum(b_paired^2) + sum(b_nopair^2))
  dot_product / (norm_a * norm_b)
}

adjusted_cosine_similarity_calc <- function(MS1a, MS2a, MS1b, MS2b, ppm = 10) {
  MS2a_tibble <- ms2_string_to_tibble(MS2a)
  MS2b_tibble <- ms2_string_to_tibble(MS2b)
  if (!ppm_judge(MS1a, MS1b, ppm)) {
    pair1 <- MS2a_tibble$ms2_mz %>% purrr::map(~ ppm_judge(.x, MS2b_tibble$ms2_mz, ppm))
    matched_pairs1 <- pair1 %>% purrr::imap(~ {
      matched_j <- which(.x)
      if (length(matched_j) > 0) {
        tibble::tibble(ms2a_index = .y, ms2b_index = matched_j)
      } else {
        NULL
      }
    }) %>% purrr::compact() %>% purrr::reduce(dplyr::bind_rows, .init = NULL)
    MS2a_tibble_adjusted <- MS2a_tibble %>% dplyr::mutate(ms2_mz = ms2_mz + MS1b - MS1a)
    pair2 <- MS2a_tibble_adjusted$ms2_mz %>% purrr::map(~ ppm_judge(.x, MS2b_tibble$ms2_mz, ppm))
    matched_pairs2 <- pair2 %>% purrr::imap(~ {
      matched_j <- which(.x)
      if (length(matched_j) > 0) {
        tibble::tibble(ms2a_index = .y, ms2b_index = matched_j)
      } else {
        NULL
      }
    }) %>% purrr::compact() %>% purrr::reduce(dplyr::bind_rows, .init = NULL)
    matched_pairs <- dplyr::bind_rows(matched_pairs1, matched_pairs2)
    if (!is.null(matched_pairs) && nrow(matched_pairs) != 0) {
      a_paired <- MS2a_tibble$ms2_intensity[matched_pairs$ms2a_index]
      b_paired <- MS2b_tibble$ms2_intensity[matched_pairs$ms2b_index]
      a_nopair <- MS2a_tibble$ms2_intensity[-matched_pairs$ms2a_index]
      b_nopair <- MS2b_tibble$ms2_intensity[-matched_pairs$ms2b_index]
      Similarity_score <- cosine_similarity(a_paired, b_paired, a_nopair, b_nopair)
    } else {
      Similarity_score <- 0
    }
  } else {
    pair <- MS2a_tibble$ms2_mz %>% purrr::map(~ ppm_judge(.x, MS2b_tibble$ms2_mz, ppm))
    matched_pairs <- pair %>% purrr::imap(~ {
      matched_j <- which(.x)
      if (length(matched_j) > 0) {
        tibble::tibble(ms2a_index = .y, ms2b_index = matched_j)
      } else {
        NULL
      }
    }) %>% purrr::compact() %>% purrr::reduce(dplyr::bind_rows, .init = NULL)
    if (!is.null(matched_pairs) && nrow(matched_pairs) != 0) {
      a_paired <- MS2a_tibble$ms2_intensity[matched_pairs$ms2a_index]
      b_paired <- MS2b_tibble$ms2_intensity[matched_pairs$ms2b_index]
      a_nopair <- MS2a_tibble$ms2_intensity[-matched_pairs$ms2a_index]
      b_nopair <- MS2b_tibble$ms2_intensity[-matched_pairs$ms2b_index]
      Similarity_score <- cosine_similarity(a_paired, b_paired, a_nopair, b_nopair)
    } else {
      Similarity_score <- 0
    }
  }
  Similarity_score
}

cosine_similarity_calc <- function(MS1a, MS2a, MS1b, MS2b, ppm = 10) {
  MS2a_tibble <- ms2_string_to_tibble(MS2a)
  MS2b_tibble <- ms2_string_to_tibble(MS2b)
  pair <- MS2a_tibble$ms2_mz %>% purrr::map(~ ppm_judge(.x, MS2b_tibble$ms2_mz, ppm))
  matched_pairs <- pair %>% purrr::imap(~ {
    matched_j <- which(.x)
    if (length(matched_j) > 0) {
      tibble::tibble(ms2a_index = .y, ms2b_index = matched_j)
    } else {
      NULL
    }
  }) %>% purrr::compact() %>% purrr::reduce(dplyr::bind_rows, .init = NULL)
  if (!is.null(matched_pairs) && nrow(matched_pairs) != 0) {
    a_paired <- MS2a_tibble$ms2_intensity[matched_pairs$ms2a_index]
    b_paired <- MS2b_tibble$ms2_intensity[matched_pairs$ms2b_index]
    a_nopair <- MS2a_tibble$ms2_intensity[-matched_pairs$ms2a_index]
    b_nopair <- MS2b_tibble$ms2_intensity[-matched_pairs$ms2b_index]
    Similarity_score <- cosine_similarity(a_paired, b_paired, a_nopair, b_nopair)
  } else {
    Similarity_score <- 0
  }
  Similarity_score
}

# 避免并行时 future.globals.maxSize 过小导致报错
options(future.globals.maxSize = 4 * 1024^3) # 4 GiB

ms2_annotation_pipeline <- function(
    file1_path,
    file2_path_options = c("library-NEG.tsv", "library-POS.tsv"),
    output_files = "result.csv",
    method = 1,
    mode = c("Negative", "Positive"),
    topn = 5,
    thread = 10,
    similarity_cutoff = 0.6,
    ppm = 10) {
  if (!file.exists(file1_path)) stop("Query file not found: ", file1_path)
  mode <- match.arg(mode)
  
  if (mode == "Positive") {
    file2_path <- file2_path_options[2]
    adduct_M_mass  <- c(0, -1.00783, -18.03437, -22.98977, -38.96371, -42.03437, 17.00274)
    adduct_2M_mass <- c(-1.00783, -18.03437, -22.98977, -38.96371)
  } else {
    file2_path <- file2_path_options[1]
    adduct_M_mass  <- c(2.01566, 1.00783, -44.99765, -59.01330, -34.96885)
    adduct_2M_mass <- c(1.00783, -44.99765)
  }
  if (!file.exists(file2_path)) stop("Library file not found: ", file2_path)
  
  old_plan <- future::plan(future::multisession, workers = thread)
  on.exit(future::plan(old_plan), add = TRUE)

  req_pkgs <- c(
    "data.table", "progressr", "future", "future.apply",
    "dplyr", "stringr", "purrr", "tibble"
  )
  for (p in req_pkgs) {
    if (!requireNamespace(p, quietly = TRUE)) stop("Missing required package: ", p)
  }

  file1 <- data.table::fread(file1_path, encoding = "UTF-8")
  file1 <- file1 %>%
    dplyr::mutate(MS1mz = as.numeric(MS1mz)) %>%
    dplyr::filter(!is.na(MS2) & !is.na(MS1mz), MS2 != "", MS1mz != "") %>%
    dplyr::mutate(
      Identity = NA, Identity_Mass = NA, Smiles = NA, MS2_similarity_score = NA,
      Confidence = NA, Other_Library_compair = NA
    )

  file2 <- data.table::fread(file2_path, encoding = "UTF-8")
  file2 <- file2 %>%
    dplyr::mutate(calculated_mass = as.numeric(calculated_mass)) %>%
    dplyr::filter(!is.na(MS2) & !is.na(calculated_mass), MS2 != "", calculated_mass != "")

  progressr::handlers(global = TRUE)
  progressr::handlers("progress")

  progressr::with_progress({
    p <- progressr::progressor(steps = nrow(file1))

    result_list <- future.apply::future_lapply(seq_len(nrow(file1)), function(i) {
      p()

      MS1_i <- file1$MS1mz[i]
      MS1_i_adduct_M  <- MS1_i + adduct_M_mass
      MS1_i_adduct_2M <- (MS1_i + adduct_2M_mass) / 2
      MS1_i_adduct_all <- c(MS1_i_adduct_M, MS1_i_adduct_2M)
      mask_idx <- vapply(
        file2$calculated_mass,
        function(x) any(ppm_judge(x, MS1_i_adduct_all, ppm = ppm)),
        logical(1)
      )
      file2_i <- file2[mask_idx, ]
      if (nrow(file2_i) == 0) {
        return(list(
          Identity = NA,
          Identity_Mass = NA,
          Smiles = NA,
          MS2_similarity_score = NA,
          Other = NA
        ))
      }

      similarity_result <- numeric(nrow(file2_i))
      for (j in seq_len(nrow(file2_i))) {
        if (method == 1) {
          similarity_result[j] <- adjusted_cosine_similarity_calc(
            file2_i$`MS1mz(exact)`[j], file2_i$MS2[j],
            MS1_i, file1$MS2[i], ppm = ppm
          )
        } else {
          similarity_result[j] <- cosine_similarity_calc(
            file2_i$`MS1mz(exact)`[j], file2_i$MS2[j],
            MS1_i, file1$MS2[i], ppm = ppm
          )
        }
      }
      file2_i$similarity <- similarity_result
      file2_i <- file2_i[file2_i$similarity > similarity_cutoff, ]
      if (nrow(file2_i) == 0) {
        return(list(
          Identity = NA, Identity_Mass = NA,
          Smiles = NA, MS2_similarity_score = NA, Other = NA
        ))
      }

      file2_i$Compound_lowercase <- tolower(file2_i$Compound)
      file2_i <- file2_i[order(-file2_i$similarity), ]
      file2_i <- file2_i[!duplicated(file2_i$Compound_lowercase), ]
      Identity      <- file2_i$Compound[1]
      Identity_Mass <- sprintf("%.4f", round(file2_i$calculated_mass[1], 4))
      Smiles        <- file2_i$Smile[1]
      Score         <- sprintf("%.4f", round(file2_i$similarity[1], 4))

      if (nrow(file2_i) > 1) {
        others <- file2_i[2:min(topn, nrow(file2_i)), ]
        others$similarity <- sprintf("%.4f", round(others$similarity, 4))
        Other <- paste(paste0(others$Compound, " (", others$similarity, ")"), collapse = "; ")
      } else {
        Other <- NA
      }

      return(list(
        Identity = Identity,
        Identity_Mass = Identity_Mass,
        Smiles = Smiles,
        MS2_similarity_score = Score,
        Other = Other
      ))
    })
  })
  file1$Identity <- sapply(result_list, `[[`, "Identity")
  file1$Identity_Mass <- sapply(result_list, `[[`, "Identity_Mass")
  file1$Smiles <- sapply(result_list, `[[`, "Smiles")
  file1$MS2_similarity_score <- sapply(result_list, `[[`, "MS2_similarity_score")
  file1$Other_Library_compair <- sapply(result_list, `[[`, "Other")
  all_result <- file1 %>% dplyr::mutate(Identity_Mass = as.character(Identity_Mass))
  
  fwrite(all_result, output_files)
  invisible(NULL)
}

# ---- Spec2Vec / MS2DeepScore：由 R 调 Python（不在此重复跑余弦；勿传 --full-qual）----
resolve_matchms_py_script <- function(script) {
  if (nzchar(script) && file.exists(script)) {
    return(normalizePath(script, winslash = "/", mustWork = TRUE))
  }
  env <- Sys.getenv("MS_AGENT_MATCHMS_PY", "")
  if (nzchar(env) && file.exists(env)) {
    return(normalizePath(env, winslash = "/", mustWork = TRUE))
  }
  ca <- commandArgs(trailingOnly = FALSE)
  ff <- grep("^--file=", ca, value = TRUE)
  if (length(ff)) {
    qual_self <- sub("^--file=", "", ff[1], fixed = FALSE)
    cand <- file.path(dirname(normalizePath(qual_self, winslash = "/", mustWork = TRUE)),
                      "Multilevel_spectral_database_matching.py")
    if (file.exists(cand)) {
      return(normalizePath(cand, winslash = "/", mustWork = TRUE))
    }
  }
  stop(
    "Cannot find Multilevel_spectral_database_matching.py. Place it next to qual_analysis.R, ",
    "or set MS_AGENT_MATCHMS_PY to the absolute script path."
  )
}

# 固定：<项目根>/ms_agent/model/（与 ms_agent/r_scripts 同属 ms_agent 包目录）
resolve_matchms_models_dir <- function(script_path) {
  rscripts <- dirname(script_path)
  agent_root <- dirname(rscripts)
  mdir <- normalizePath(file.path(agent_root, "model"), winslash = "/", mustWork = FALSE)
  if (!dir.exists(mdir)) {
    stop("Fixed model directory does not exist: ", mdir, " (put the spec2vec and ms2deepscore model files under ms_agent/model/).")
  }
  mdir
}

resolve_four_method_merge_py_script <- function() {
  env <- Sys.getenv("MS_AGENT_FOUR_METHOD_MERGE_PY", "")
  if (nzchar(env) && file.exists(env)) {
    return(normalizePath(env, winslash = "/", mustWork = TRUE))
  }
  ca <- commandArgs(trailingOnly = FALSE)
  ff <- grep("^--file=", ca, value = TRUE)
  if (length(ff)) {
    qual_self <- sub("^--file=", "", ff[1], fixed = FALSE)
    agent_root <- dirname(dirname(normalizePath(qual_self, winslash = "/", mustWork = TRUE)))
    cand <- file.path(agent_root, "analysis", "merge_four_method_annotations.py")
    if (file.exists(cand)) {
      return(normalizePath(cand, winslash = "/", mustWork = TRUE))
    }
  }
  stop(
    "Cannot find merge_four_method_annotations.py. Confirm it exists under ms_agent/analysis/, ",
    "or set MS_AGENT_FOUR_METHOD_MERGE_PY to the absolute script path."
  )
}

resolve_reranked_score_py_script <- function() {
  env <- Sys.getenv("MS_AGENT_RERANKED_SCORE_PY", "")
  if (nzchar(env) && file.exists(env)) {
    return(normalizePath(env, winslash = "/", mustWork = TRUE))
  }
  ca <- commandArgs(trailingOnly = FALSE)
  ff <- grep("^--file=", ca, value = TRUE)
  if (length(ff)) {
    qual_self <- sub("^--file=", "", ff[1], fixed = FALSE)
    agent_root <- dirname(dirname(normalizePath(qual_self, winslash = "/", mustWork = TRUE)))
    cand <- file.path(agent_root, "analysis", "score_reranked_annotations.py")
    if (file.exists(cand)) {
      return(normalizePath(cand, winslash = "/", mustWork = TRUE))
    }
  }
  stop(
    "Cannot find score_reranked_annotations.py. Confirm it exists under ms_agent/analysis/, ",
    "or set MS_AGENT_RERANKED_SCORE_PY to the absolute script path."
  )
}

resolve_four_method_rerank_py_script <- function() {
  env <- Sys.getenv("MS_AGENT_FOUR_METHOD_RERANK_PY", "")
  if (nzchar(env) && file.exists(env)) {
    return(normalizePath(env, winslash = "/", mustWork = TRUE))
  }
  ca <- commandArgs(trailingOnly = FALSE)
  ff <- grep("^--file=", ca, value = TRUE)
  if (length(ff)) {
    qual_self <- sub("^--file=", "", ff[1], fixed = FALSE)
    agent_root <- dirname(dirname(normalizePath(qual_self, winslash = "/", mustWork = TRUE)))
    cand <- file.path(agent_root, "analysis", "four_method_rerank.py")
    if (file.exists(cand)) {
      return(normalizePath(cand, winslash = "/", mustWork = TRUE))
    }
  }
  stop(
    "Cannot find four_method_rerank.py. Confirm it exists under ms_agent/analysis/, ",
    "or set MS_AGENT_FOUR_METHOD_RERANK_PY to the absolute script path."
  )
}

run_four_method_python <- function(py_args) {
  python_bin <- Sys.getenv("MS_AGENT_PYTHON", "")
  if (!nzchar(python_bin)) {
    python_bin <- Sys.which("python")
  }
  if (nzchar(python_bin)) {
    status <- system2(python_bin, args = shQuote(py_args), wait = TRUE)
  } else {
    conda_bin <- Sys.which("conda")
    if (!nzchar(conda_bin)) {
      stop("python/conda not found in PATH; cannot run qualitative Python helper")
    }
    status <- system2(conda_bin, args = c("run", "-n", "spec2vec", "python", shQuote(py_args)), wait = TRUE)
  }
  if (!identical(as.integer(status), 0L)) {
    stop("Python helper failed, exit code: ", status)
  }
  invisible(NULL)
}

run_four_method_merge_python <- function(output_dir, qual_base) {
  out <- normalizePath(output_dir, winslash = "/", mustWork = FALSE)
  required_files <- c(
    file.path(out, paste0(qual_base, "_CS_result.csv")),
    file.path(out, paste0(qual_base, "_ACS_result.csv")),
    file.path(out, paste0(qual_base, "_Spec2Vec_result.csv")),
    file.path(out, paste0(qual_base, "_MS2DeepScore_result.csv"))
  )
  missing <- required_files[!file.exists(required_files)]
  if (length(missing) > 0) {
    stop("Four-method merge failed; missing result files: ", paste(missing, collapse = ", "))
  }

  script <- resolve_four_method_merge_py_script()
  py_args <- c(
    script,
    "--out_dir", out,
    "--base", qual_base,
    "--output", "4methodall_combinde_result.csv"
  )
  run_four_method_python(py_args)
  cat("OK: Four-method combined result written under --out.\n")
  invisible(NULL)
}

run_four_method_rerank_python <- function(output_dir) {
  out <- normalizePath(output_dir, winslash = "/", mustWork = FALSE)
  combined_file <- file.path(out, "4methodall_combinde_result.csv")
  reranked_file <- file.path(out, "4methodall_combinde_result_reranked.csv")
  backend <- tolower(trimws(Sys.getenv("MS_AGENT_FOUR_METHOD_RERANK", "auto")))
  if (!nzchar(backend)) {
    backend <- "auto"
  }
  if (backend %in% c("skip", "off", "none")) {
    cat("SKIP: Four-method rerank disabled (MS_AGENT_FOUR_METHOD_RERANK=", backend, ").\n", sep = "")
    return(invisible(NULL))
  }
  if (file.exists(reranked_file)) {
    rerank_stale <- FALSE
    if (file.exists(combined_file)) {
      combined_mtime <- file.info(combined_file)$mtime
      reranked_mtime <- file.info(reranked_file)$mtime
      rerank_stale <- !is.na(combined_mtime) && !is.na(reranked_mtime) && combined_mtime > reranked_mtime
    }
    if (!rerank_stale) {
      cat("SKIP: Reranked qualitative result already exists: ", reranked_file, "\n", sep = "")
      return(invisible(NULL))
    }
    cat("NOTE: Combined result is newer than reranked file; re-running four-method rerank.\n")
  }
  if (!file.exists(combined_file)) {
    stop("Four-method rerank failed, missing combined result file: ", combined_file)
  }

  script <- resolve_four_method_rerank_py_script()
  py_args <- c(
    script,
    "--input", combined_file,
    "--output", reranked_file,
    "--backend", backend
  )
  batch_size <- trimws(Sys.getenv("MS_AGENT_RERANK_BATCH_SIZE", ""))
  if (!nzchar(batch_size)) {
    batch_size <- trimws(Sys.getenv("MS_AGENT_DEEPSEEK_RERANK_BATCH_SIZE", ""))
  }
  if (nzchar(batch_size)) {
    py_args <- c(py_args, "--batch-size", batch_size)
  }
  workers <- trimws(Sys.getenv("MS_AGENT_RERANK_WORKERS", ""))
  if (!nzchar(workers)) {
    workers <- trimws(Sys.getenv("MS_AGENT_DEEPSEEK_RERANK_WORKERS", ""))
  }
  if (nzchar(workers)) {
    py_args <- c(py_args, "--workers", workers)
  }
  api_key_env <- trimws(Sys.getenv("MS_AGENT_RERANK_API_KEY_ENV", ""))
  if (!nzchar(api_key_env)) {
    api_key_env <- trimws(Sys.getenv("MS_AGENT_DEEPSEEK_API_KEY_ENV", ""))
  }
  if (nzchar(api_key_env)) {
    py_args <- c(py_args, "--api-key-env", api_key_env)
  }
  base_url <- trimws(Sys.getenv("MS_AGENT_RERANK_BASE_URL", ""))
  if (!nzchar(base_url)) {
    base_url <- trimws(Sys.getenv("MS_AGENT_DEEPSEEK_BASE_URL", ""))
  }
  if (nzchar(base_url)) {
    py_args <- c(py_args, "--base-url", base_url)
  }
  model <- trimws(Sys.getenv("MS_AGENT_RERANK_MODEL", ""))
  if (nzchar(model)) {
    py_args <- c(py_args, "--model", model)
  }

  run_four_method_python(py_args)
  cat("OK: Four-method reranked result written under --out (backend=", backend, ").\n", sep = "")
  invisible(NULL)
}

run_reranked_score_python <- function(output_dir, library_file = "") {
  out <- normalizePath(output_dir, winslash = "/", mustWork = FALSE)
  combined_file <- file.path(out, "4methodall_combinde_result.csv")
  reranked_file <- file.path(out, "4methodall_combinde_result_reranked.csv")
  if (!file.exists(reranked_file)) {
    cat("SKIP: Reranked qualitative result not found: ", reranked_file, "\n", sep = "")
    return(invisible(NULL))
  }
  if (!file.exists(combined_file)) {
    stop("Reranked scoring failed, missing combined result file: ", combined_file)
  }

  script <- resolve_reranked_score_py_script()
  py_args <- c(
    script,
    "--combined", combined_file,
    "--reranked", reranked_file,
    "--output", reranked_file,
    "--threshold", "0.9",
    "--all-output", file.path(out, "all.csv"),
    "--nomatch-output", file.path(out, "nomatch.csv")
  )
  if (nzchar(library_file)) {
    py_args <- c(py_args, "--library", normalizePath(library_file, winslash = "/", mustWork = TRUE))
  }

  run_four_method_python(py_args)
  cat("OK: Reranked qualitative annotation scores written.\n")
  invisible(NULL)
}

ms2_annotation_pipeline_matchms_python <- function(
    file1_path,
    output_dir = ".",
    mode = c("Negative", "Positive"),
    database = "",
    directory = "",
    script = "",
    topn = 5L,
    similarity_cutoff = 0.5,
    ppm = 15) {
  mode <- match.arg(mode)
  out <- normalizePath(output_dir, winslash = "/", mustWork = FALSE)
  dir.create(out, showWarnings = FALSE, recursive = TRUE)
  qual_abs <- normalizePath(file1_path, winslash = "/", mustWork = TRUE)
  qual_base <- tools::file_path_sans_ext(basename(qual_abs))
  method_outputs <- list(
    Spec2Vec = list(method = 0L, file = file.path(out, paste0(qual_base, "_Spec2Vec_result.csv"))),
    MS2DeepScore = list(method = 1L, file = file.path(out, paste0(qual_base, "_MS2DeepScore_result.csv")))
  )
  pending_methods <- method_outputs[!vapply(method_outputs, function(x) file.exists(x$file), logical(1))]

  for (name in names(method_outputs)) {
    if (file.exists(method_outputs[[name]]$file)) {
      cat("SKIP: ", name, " result already exists: ", method_outputs[[name]]$file, "\n", sep = "")
    }
  }
  if (length(pending_methods) == 0) {
    return(invisible(NULL))
  }

  script <- resolve_matchms_py_script(script)
  resolve_matchms_models_dir(script)
  py_base_args <- c(
    script,
    "--qual", qual_abs,
    "--out", out,
    "--mode", mode,
    "--topn", as.character(topn),
    "--similarity-cutoff", as.character(similarity_cutoff),
    "--ppm", as.character(ppm)
  )
  if (nzchar(database)) {
    py_base_args <- c(py_base_args, "--database", normalizePath(database, winslash = "/", mustWork = TRUE))
  }
  if (nzchar(directory)) {
    py_base_args <- c(py_base_args, "--directory", normalizePath(directory, winslash = "/", mustWork = TRUE))
  }

  conda_bin <- Sys.which("conda")
  if (!nzchar(conda_bin)) {
    stop("conda not found in PATH; this pipeline is fixed to conda run -n spec2vec python")
  }

  for (name in names(pending_methods)) {
    py_args <- c(py_base_args, "--method", as.character(pending_methods[[name]]$method))
    wrap_args <- c("run", "-n", "spec2vec", "python", shQuote(py_args))
    status <- system2(conda_bin, args = wrap_args, wait = TRUE)

    if (!identical(as.integer(status), 0L)) {
      stop("Python matchms ", name, " pipeline failed in conda env spec2vec, exit code: ", status)
    }
    cat("OK: ", name, " matchms finished (all under --out).\n", sep = "")
  }
  invisible(NULL)
}
option_list <- list(
  make_option(c("--directory"), type = "character", default = "", help = "Optional working directory"),
  make_option(c("--qual"), type = "character", default = NULL, help = "Input qualitative table (csv/tsv/xlsx)"),
  make_option(c("--mode"), type = "character", default = "Negative", help = "MS mode: Negative or Positive"),
  make_option(c("--out"), type = "character", default = "out", help = "Output directory"),
  make_option(c("--database"), type = "character", default = "", help = "Database directory; default <working_dir>/../database")
)
opt <- parse_args(OptionParser(option_list = option_list))

if (nzchar(opt$directory)) {
  setwd(opt$directory)
}

if (is.null(opt$qual)) stop("--qual is required (qualitative identification table)")
if (!file.exists(opt$qual)) stop(paste("qual file not found:", opt$qual))

out_dir <- opt$out
dir.create(out_dir, showWarnings = FALSE, recursive = TRUE)
qual_base <- tools::file_path_sans_ext(basename(opt$qual))

safe_nzchar <- function(x) {
  !is.null(x) && length(x) > 0 && nzchar(x)
}

base_dir <- if (safe_nzchar(opt$directory)) opt$directory else getwd()
db_dir_opt <- if (!is.null(opt$database)) opt$database else ""
db_dir <- if (safe_nzchar(db_dir_opt)) db_dir_opt else file.path(base_dir, "..", "database")
db_dir <- normalizePath(db_dir, winslash = "/", mustWork = FALSE)

lib_neg <- file.path(db_dir, "library-NEG.tsv")
lib_pos <- file.path(db_dir, "library-POS.tsv")

cs_result_file <- file.path(out_dir, paste0(qual_base, "_CS_result.csv"))
acs_result_file <- file.path(out_dir, paste0(qual_base, "_ACS_result.csv"))

if (file.exists(cs_result_file)) {
  cat("SKIP: Cosine Similarity result already exists: ", cs_result_file, "\n", sep = "")
} else {
  result <- ms2_annotation_pipeline(
    file1_path = opt$qual,
    file2_path_options = c(lib_neg, lib_pos),
    output_files = cs_result_file,
    method = 0,
    mode = opt$mode,
    topn = 5,
    thread = 25,
    similarity_cutoff = 0,
    ppm = 20
  )
  cat("OK: Cosine Similarity Match finished (all under --out).\n")
}

if (file.exists(acs_result_file)) {
  cat("SKIP: Adjusted Cosine Similarity result already exists: ", acs_result_file, "\n", sep = "")
} else {
  result <- ms2_annotation_pipeline(
    file1_path = opt$qual,
    file2_path_options = c(lib_neg, lib_pos),
    output_files = acs_result_file,
    method = 1,
    mode = opt$mode,
    topn = 5,
    thread = 25,
    similarity_cutoff = 0,
    ppm = 20
  )
  cat("OK: Adjusted Cosine Similarity Match finished (all under --out).\n")
}

qual_abs <- normalizePath(opt$qual, winslash = "/", mustWork = TRUE)
ms2_annotation_pipeline_matchms_python(
  file1_path = qual_abs,
  output_dir = normalizePath(out_dir, winslash = "/", mustWork = FALSE),
  mode = opt$mode,
  database = db_dir,
  directory = opt$directory,
  script = Sys.getenv("MS_AGENT_MATCHMS_PY", ""),
  topn = 5L,
  similarity_cutoff = 0,
  ppm = 20
)
cat("OK: Spec2Vec + MS2DeepScore (matchms) finished (all under --out).\n")

run_four_method_merge_python(
  output_dir = normalizePath(out_dir, winslash = "/", mustWork = FALSE),
  qual_base = qual_base
)

run_four_method_rerank_python(
  output_dir = normalizePath(out_dir, winslash = "/", mustWork = FALSE)
)

run_reranked_score_python(
  output_dir = normalizePath(out_dir, winslash = "/", mustWork = FALSE),
  library_file = if (opt$mode == "Positive") lib_pos else lib_neg
)
