# DeepMS

DeepMS is a multi-agent AI analyst for automated end-to-end LC-MS/MS workflows. It provides a command-line interface that coordinates data discovery, LLM-assisted planning, LC-MS method generation, injection-sequence generation, qualitative data processing, quantitative data processing and standardized report generation.

This repository is prepared as a source-code release for manuscript review and public code sharing. The `scripts/` directory contains all analysis and visualization scripts. Raw mass spectrometry data and spectral libraries are available at https://doi.org/10.6084/m9.figshare.32842232.

## System Requirements

### Operating System

DeepMS is developed and tested on both Windows and Linux systems. 

### Programming Languages

- Python 3.9 or later
- R 4.4 or later is recommended for the bundled R workflows

### Non-Standard Hardware

No GPU or other non-standard hardware is required for the core command-line workflows. Runtime and memory usage depend on mzML file size and the number of samples.

### External Tools

- Playwright Chromium is required only for PDF evidence/report export.
- Vendor raw-file conversion should be performed outside DeepMS, for example with ProteoWizard `msconvert`.

## Installation

### 1. Create A Conda Environment and Install Basic Dependencies

```bash
conda create -n DeepMS python=3.9 -y
conda activate DeepMS

python -m pip install -U pip
pip install -r requirements.txt
```

### 2. Install Playwright Chromium For Optional PDF Export

```bash
python -m playwright install chromium
```

This step is required only if you export PDF reports or PDF evidence pages. HTML report generation does not require this browser installation.

### 3. Install R Dependencies

R packages are not listed in Python `requirements.txt`. They are installed through:

```bash
Rscript requirements-r.R
```

This installs CRAN packages such as `optparse`, `dplyr`, `data.table`, `future`, and `tidyverse`, and Bioconductor packages such as `xcms`, `MsExperiment`, `Spectra`, and `MSnbase`.

`DeepMDRB` is not a required dependency. Background-removal logic used by DeepMS is included directly in the bundled R scripts.

### 4. Optional Model Files For Spectral Similarity Workflows

Spec2Vec/MS2DeepScore workflows expect model files under:

```text
ms_agent/model/
```

Large model weights are not committed to this repository by default. Download the required pretrained model files from the upstream projects and place them in `ms_agent/model/`:

- `spec2vec_UniqueInchikeys_ratio05_filtered_iter_50.model`: download the Spec2Vec UniqueInChIKey pretrained model from the Spec2Vec GNPS data-analysis release documented at https://github.com/iomega/spec2vec_gnps_data_analysis. 
- `ms2deepscore_model.pt`: download the pretrained MS2DeepScore model documented at https://github.com/matchms/ms2deepscore. 

## Demo and Test Data

Use `TUTORIAL.md` as the executable demo and smoke-test guide. After downloading the demo data, place the selected files under the matching `input_data/` subdirectory, then run one of the tutorial commands or prompts and check the tutorial's listed output folder.

A small demo workflow is expected to finish in a few minutes after dependencies are installed; full LC-MS/MS analyses may take tens of minutes to hours depending on data size.

## Quick Start

Place input data in the appropriate `input_data/` subdirectory. LLM-assisted planning requires an OpenAI-compatible API key. By default, DeepMS reads the key from `MS_AGENT_LLM_API_KEY`. Then run from the project root.

Example with an inline LLM plan:

```bash
export MS_AGENT_LLM_API_KEY="your_api_key"

python -m ms_agent.cli run \
  --out out \
  --llm-plan "Run qualitative analysis on mzML files under input_data/qual_data and generate an HTML report."
```

Example with a UTF-8 plan file:

```bash
export MS_AGENT_LLM_API_KEY="your_api_key"

python -m ms_agent.cli run \
  --out out \
  --llm-plan-file plan.txt \
```

The LLM planner selects analysis type and data paths from the scanned `input_data/` layout.

See `TUTORIAL.md` for prompt examples and workflow-specific tutorials.

## License

This project is released under the MIT License. See `LICENSE` for details.
