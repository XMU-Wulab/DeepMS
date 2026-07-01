# DeepMS Tutorial And Prompt Cookbook

This tutorial shows how to use DeepMS with natural-language prompts. It is intended to complement `README.md`: the README describes installation and publication metadata, while this file focuses on practical prompt examples.

Demo and manuscript data are available at:

```text
https://doi.org/10.6084/m9.figshare.32842232
```

Download the required files from figshare, place them under the corresponding `input_data/` subdirectories, install the dependencies described in `README.md`, and run the commands below from the project root. Vendor raw files such as `.raw` and `.wiff` should be converted to open `.mzML` files before analysis, for example with ProteoWizard `msconvert`.

## General Command Pattern

Set your API key before running LLM-assisted workflows:

```bash
export MS_AGENT_LLM_API_KEY="your_api_key"
```

Most workflows can be launched with:

```bash
python -m ms_agent.cli run \
  --out out \
  --llm-plan "YOUR PROMPT HERE" \
  --llm-base-url https://api.openai.com \
  --llm-api-key-env MS_AGENT_LLM_API_KEY
```

For longer prompts, put the prompt in a UTF-8 text file:

```bash
python -m ms_agent.cli run \
  --out out \
  --llm-plan-file plan.txt \
  --llm-api-key-env MS_AGENT_LLM_API_KEY
```

## Prompt Overview

| Goal | Put Input Files Under | Example Prompt | Expected Workflow | Main Output |
| --- | --- | --- | --- | --- |
| LC-MS/MS method generation | `input_data/instrument_params/` | "Generate an LC-MS/MS method file from the instrument parameter CSV." | `analysis=lcms_params` | `out/LCMS_Parameters/` |
| SCIEX Analyst sequence generation | `input_data/sequence_settings/` | "Generate a SCIEX Analyst injection sequence from the sequence CSV." | `analysis=lcms_sequence` | `out/LCMS_Sequence/` |
| Qualitative mzML analysis | `input_data/qual_data/` | "Run qualitative analysis on the mzML files." | `analysis=qual` | `out/report.html`, qualitative tables and figures |
| Novel compound annotation | `input_data/qual_data/novel_compounds/` | "Annotate unknown peaks from the novel compound table." | `analysis=qual_novel` | `out/qual_denova/` |
| Single-analyte methodology injection-scheme generation | `input_data/methodology_data/scheme/` | "Generate a single-analyte methodology injection scheme from the methodology parameter workbook." | `analysis=methodology`, `methodology_task=plan_generate` | `out/methodology/scheme/` |
| Multi-analyte methodology injection-scheme generation | `input_data/methodology_data/scheme/` | "Generate a multi-analyte methodology injection scheme from the methodology parameter workbook." | `analysis=methodology`, `methodology_task=plan_generate` | `out/methodology/scheme/` |
| Single-analyte methodology validation assessment | `input_data/methodology_data/data/`, `input_data/methodology_data/scheme/` | "Assess the single-analyte methodology validation results and generate the methodology evaluation report." | `analysis=methodology`, `methodology_task=plan_analyze` | `out/methodology/development/` |
| Multi-analyte methodology validation assessment | `input_data/methodology_data/data/`, `input_data/methodology_data/scheme/` | "Assess the multi-analyte methodology validation results and generate the methodology evaluation report." | `analysis=methodology`, `methodology_task=plan_analyze` | `out/methodology/development/` |
| Single-analyte PK injection-scheme generation | `input_data/quant_data/pk/scheme/` | "Generate a single-analyte PK injection scheme from the PK parameter workbook." | `analysis=pk_plan_generate` | `out/quant/pk/scheme/` and/or input scheme folder |
| Multi-analyte PK injection-scheme generation | `input_data/quant_data/pk/scheme/` | "Generate a multi-analyte PK injection scheme from the PK parameter workbook." | `analysis=pk_plan_generate` | `out/quant/pk/scheme/` and/or input scheme folder |
| Single-analyte PK result analysis | `input_data/quant_data/pk/data/`, `input_data/quant_data/pk/scheme/` | "Run single-analyte PK analysis for the mzML batch using the PK scheme." | `analysis=quant_pk` | `out/quant/pk/results/` |
| Multi-analyte PK result analysis | `input_data/quant_data/pk/data/`, `input_data/quant_data/pk/scheme/` | "Run multi-analyte PK analysis for the mzML batch using the PK scheme." | `analysis=quant_pk` | `out/quant/pk/results/` |
| ISR injection-scheme generation | `input_data/quant_data/isr/scheme/` | "Generate an ISR injection scheme from the ISR parameter workbook and PK curve CSV." | `analysis=isr_plan_generate` | `out/quant/isr/scheme/` |
| ISR result analysis | `input_data/quant_data/isr/data/`, `input_data/quant_data/isr/scheme/` | "Run ISR analysis using the ISR data and injection scheme." | `analysis=quant_isr` | `out/quant/isr/results/` |

## Input File Requirements

Use the folder names below exactly, because the planner and workflow router use the `input_data/` layout to infer the intended task. Vendor raw files such as `.raw` and `.wiff` should be converted to open `.mzML` files before analysis, for example with ProteoWizard `msconvert`.

### LC-MS/MS Method Generation

Input folder:

```text
input_data/instrument_params/
```

Required input files:

- default quantitative method input file: `quan_params_input.csv`;
- default qualitative/IDA method input file: `qual_params_input.csv`;
- the CSV should contain the compound or transition information required for method generation, such as analyte name, precursor ion, product ion, polarity or acquisition mode, and template-related method parameters.

Notes:

- DeepMS uses bundled `.dam` templates under `ms_agent/lcms_params/templates/`.
- If the prompt does not specify a special mode, the default quantitative LC-MS/MS template is used.

### SCIEX Analyst Sequence Generation

Input folder:

```text
input_data/sequence_settings/
```

Required input files:

- default sequence input file: `sequence_input.csv`;
- the CSV should describe the injection order and sample information required by SCIEX Analyst, such as sample name, sample type, vial position, acquisition method, and output data filename.

Notes:

- DeepMS uses the bundled `ms_agent/lcms_sequence/sequence_template.dab`.
- The generated sequence is written under `out/LCMS_Sequence/`.

### Qualitative mzML Analysis

Input folder:

```text
input_data/qual_data/
```

Required input files:

- one or more converted `.mzML` files; there is no fixed filename requirement;
- if positive/negative mode is separated manually, place the files in clear subfolders such as `POS/` and `NEG/`.

Notes:

- Vendor raw files should be converted to `.mzML` before running DeepMS.
- Large pretrained model files should be placed under `ms_agent/model/` when required.
- The optional LLM-based reranking step can be slow when called directly through the API, especially for large qualitative result tables. For faster or more controllable review, users may export the candidate annotation table and use an LLM web interface manually with the reranking prompt template provided in this repository `prompts/`.
- Manual reranking is intended as an optional post-processing step. The main qualitative workflow can still run without LLM reranking.

### Novel Compound Annotation

Input folder:

```text
input_data/qual_data/novel_compounds/
```

Required input files:

- recommended default unknown-peak table name: `novel_compounds.xlsx`;
- alternatively, one unknown-peak table in `.xlsx`, `.csv`, or `.tsv` format can be used.

The table should contain enough information for compound annotation, such as observed m/z, retention time, ion mode or adduct information, and any candidate formula, MS/MS fragment, or preliminary annotation columns available from upstream processing.

### Single-Analyte Methodology Injection-Scheme Generation

Input folder:

```text
input_data/methodology_data/scheme/
```

Required input files:

- recommended single-analyte methodology parameter workbook: `methodology_analysis_input_template.xlsx`;
- if only one suitable `.xlsx` file is present in `input_data/methodology_data/scheme/`, the planner can use that file as the methodology parameter workbook.

The workbook should define the validation experiment design, including analyte information, concentration levels, QC levels, precision and accuracy settings, recovery or matrix-effect settings if applicable, and injection-scheme rules.

Expected generated file:

- `injection_scheme_input.xlsx`.

### Multi-Analyte Methodology Injection-Scheme Generation

Input folder:

```text
input_data/methodology_data/scheme/
```

Required input files:

- recommended multi-analyte methodology parameter workbook: `methodology_analysis_input_template_multicompound.xlsx`;
- if only one suitable multi-analyte `.xlsx` file is present in `input_data/methodology_data/scheme/`, the planner can use that file as the methodology parameter workbook.

The workbook should define the analyte list, internal-standard mapping, concentration levels for each analyte, validation experiment design, QC settings, and injection-scheme rules.

Expected generated file:

- `injection_scheme_input_multicompound.xlsx`.

### Single-Analyte Methodology Validation Assessment

Input folders:

```text
input_data/methodology_data/data/
input_data/methodology_data/scheme/
```

Required input files:

- methodology validation Batch folders containing converted `.mzML` files under `input_data/methodology_data/data/`;
- default methodology injection scheme: `input_data/methodology_data/scheme/injection_scheme_input.xlsx`;
- default single-analyte methodology result-analysis input template: `input_data/methodology_data/data/methodology_results_analysis_input_template.xlsx`.

Notes:

- The Batch folder names and sample identifiers should be consistent with the injection scheme.
- The generated report is written under `out/methodology/development/`.

### Multi-Analyte Methodology Validation Assessment

Input folders:

```text
input_data/methodology_data/data/
input_data/methodology_data/scheme/
```

Required input files:

- methodology validation Batch folders containing converted `.mzML` files under `input_data/methodology_data/data/`;
- default multi-analyte methodology injection scheme: `input_data/methodology_data/scheme/injection_scheme_input_multicompound.xlsx`;
- default multi-analyte methodology result-analysis input template: `input_data/methodology_data/data/methodology_results_analysis_input_template_multicompound.xlsx`.

Notes:

- Multi-analyte methodology assessment requires both the multi-analyte injection scheme and the multi-analyte result-analysis input template.
- The Batch folder names and sample identifiers should be consistent with the injection scheme.
- The generated report is written under `out/methodology/development/`.

### Single-Analyte PK Injection-Scheme Generation

Input folder:

```text
input_data/quant_data/pk/scheme/
```

Required input files:

- default single-analyte PK parameter workbook: `PK_analysis_input_template.xlsx`;
- the workbook should define the analyte, internal standard if used, concentration levels, sample groups, time points, replicate settings, and injection-scheme rules.

Expected generated file:

- `injection_scheme_input.xlsx`.

### Multi-Analyte PK Injection-Scheme Generation

Input folder:

```text
input_data/quant_data/pk/scheme/
```

Required input files:

- default multi-analyte PK scheme-generation workbook: `PK_analysis_input_template_multiple_compounds.xlsx`;
- filenames containing `multiple_compounds` or `multi_compound` are treated as multi-analyte PK scheme-generation inputs;
- the workbook should contain the analyte list, internal-standard mapping if used, sample groups, time points, replicate settings, and injection-scheme rules.

Expected generated file:

- `injection_scheme_input_multicompound.xlsx`.

### Single-Analyte PK Result Analysis

Input folders:

```text
input_data/quant_data/pk/data/
input_data/quant_data/pk/scheme/
```

Required input files:

- converted `.mzML` files for the PK batch under `input_data/quant_data/pk/data/`;
- default PK injection scheme: `input_data/quant_data/pk/scheme/injection_scheme_input.xlsx`;
- default single-analyte PK analysis input template: `PK_analysis_input_template.xlsx`;
- the template may be placed under `input_data/quant_data/pk/data/` or next to the selected injection scheme.

The sample names in the mzML files should match the sample names or injection identifiers in the scheme workbook.

### Multi-Analyte PK Result Analysis

Input folders:

```text
input_data/quant_data/pk/data/
input_data/quant_data/pk/scheme/
```

Required input files:

- converted `.mzML` files for the PK batch under `input_data/quant_data/pk/data/`;
- default multi-analyte PK injection scheme: `input_data/quant_data/pk/scheme/injection_scheme_input_multicompound.xlsx`;
- default multi-analyte PK analysis input template: `input_data/quant_data/pk/data/PK_analysis_input_template_multicompound.xlsx`;

The scheme should specify sample/time-point metadata, while the analysis input template should specify analyte-specific transitions, calibration settings, QC settings, and internal-standard mapping.

### ISR Injection-Scheme Generation

Input folder:

```text
input_data/quant_data/isr/scheme/
```

Required input files:

- default ISR input template: `ISR_analysis_input_template.xlsx`;
- default PK curve input pattern: `pk_curve_data*.csv`, for example `pk_curve_data.csv`;
- the PK curve CSV should come from the PK analysis output and should contain the PK concentration-time information used to select ISR samples.

Expected generated file:

- `injection_scheme_input.xlsx`.

### ISR Result Analysis

Input folders:

```text
input_data/quant_data/isr/data/
input_data/quant_data/isr/scheme/
```

Required input files:

- converted `.mzML` files for the ISR batch under `input_data/quant_data/isr/data/`;
- default ISR injection scheme: `input_data/quant_data/isr/scheme/injection_scheme_input.xlsx`;
- default ISR input template: `input_data/quant_data/isr/scheme/ISR_analysis_input_template.xlsx`.

The sample identifiers in the ISR mzML files should match the ISR scheme.
