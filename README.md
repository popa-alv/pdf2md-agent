# pdf2md-agent

A Python tool to convert and keep PDF notes synchronized with their Markdown (`.md`) counterparts inside `Markdown AI` (or `Markdown IA`) subfolders.

It combines deterministic text extraction and multiple-choice exam answer-key extraction with a vision-assisted workflow (`opencode/nemotron-3.5-super-vl-free`) for diagrams, schematics, and complex tables, automatically verifying syntax and word coverage before publishing.

> **Platform note:** The directory-junction installer (`skills\instalar.ps1`) and OneDrive `OFFLINE` placeholder detection target **Windows**.

---

## Preparing PDFs for Codex or Other Assistants

`preparar_local.py` takes a local PDF and an explicit output path. It uses `pdfplumber` (tested with 0.11.9) and the renderer included as its dependency. The command works without OpenCode, Poppler, Tesseract, or credentials. If your Python environment already has `pdfplumber`, you can run it directly. For a fresh environment, `python -m pip install "pdfplumber>=0.11.9"` is enough.

```powershell
# Generate Markdown and flag pages that require checking the original PDF
python preparar_local.py 'Notes.pdf' --salida 'Prepared/Notes.md'

# Check an existing Markdown file and export only the flagged pages as PNGs
python preparar_local.py 'Notes.pdf' --comprobar 'Prepared/Notes.md' --imagenes 'Prepared/Images' --json
```

The Markdown preserves extracted text and `<!-- pág. N -->` markers. Each flagged page includes a link back to the original. `--comprobar` leaves existing Markdown intact and compares each block against the extracted text of the corresponding page. It catches missing numbers and operators such as `≤` or `≥` even if they appear on other pages, and counts repetitions within the same block. It also flags text coverage below 95%, missing or duplicate markers, pending transcriptions, and `[ilegible]` marks. If an older Markdown file lacks page markers, per-page coverage is left unchecked.

The detector also looks for images, vector paths, possible multi-column layouts, annotations, and extraction issues. A page can preserve 100% of its words and still require the original to verify axes, colors, table cells, notation, or arrow direction. Local mode is conservative with blank pages and decorations. Small elements and some visual structures may escape detection. Scans without a text layer should be inspected in the PDF or as PNGs. The OpenCode workflow described below remains useful when you want OCR and persistent visual transcription.

| Report strategy | Material for the assistant |
|---|---|
| `markdown` | The Markdown file or the text pages needed for the task. |
| `markdown_y_paginas` | The Markdown plus the relevant flagged pages. Attach their PNGs if the assistant cannot access the local PDF. |
| `pdf` | The original PDF when you need most of the document and half or more of its pages are flagged. If you only need a few pages, use those pages. |

`--salida` allows repeating an identical output and refuses to overwrite a different file. `--comprobar` exits with `0` when no issues are found, `1` when checking the original is recommended, and `2` on failure. `--json` includes the flagged pages, reasons, paths, and Markdown character count. Local mode operates strictly on the paths you pass and does not use the configured roots registry.

### Markdown, PDF, and HTML for Planning Workflows

| Input | Practical effect |
|---|---|
| Textual Markdown | Searchable and readable by section. Works well for definitions, procedures, and verified simple tables. When both formats end up as the same text in the assistant, savings come from selecting sections, removing noise, and reusing the conversion. |
| Full PDF | Preserves original layout and visual detail. In the Responses API with a vision-capable model, both text and page images are ingested, which can increase token usage. In ChatGPT, documentation distinguishes between attaching a PDF directly to a chat and storing it as a project or knowledge file. [File inputs in the API](https://developers.openai.com/api/docs/guides/file-inputs) · [Files and images in ChatGPT](https://help.openai.com/en/articles/8555545-uploading-images-and-files-in-chatgpt) |
| Markdown + PNG pages | Restores visual detail for the pages that matter. A local link inside Markdown does not attach the image in another chat; attach the corresponding PNGs or grant access to the original PDF. |
| HTML | Useful if you need merged-cell tables or a navigable view. The assistant must process the structure and receive images via a supported mechanism. For instance, the Responses API extracts text from non-PDF formats and does not ingest embedded images. [File inputs in the API](https://developers.openai.com/api/docs/guides/file-inputs) |

When planning across multiple documents, start by locating the relevant sections in Markdown. Add the visual pages backing each decision and keep the document name and page number in references. In long-context retrieval experiments, the position of information within the context affected answer accuracy. [Liu et al., *Lost in the Middle*](https://aclanthology.org/2024.tacl-1.9/)

The project's synthetic tests use three-page PDFs. The text-only PDF selects **0** visual pages, the mixed PDF **1**, and the chart PDF **3**. For the mixed PDF, you can reduce attached visual pages from three to one when Markdown suffices for the other two. Actual quota depends on the model, client, and how files are attached; the test does not call a model.

In OpenCode, the included `pdf-visual` template specifies the visual transcription model. The sync CLI prepares and validates files, and the user invokes the subagent from OpenCode. Model availability depends on your configured provider. [OpenCode Agents](https://opencode.ai/docs/agents/) · [OpenCode Models](https://opencode.ai/docs/models/)

---

## Folder Convention

The system uses **explicit opt-in per folder**:

```text
Subject\Notes\
├── Topic 1.pdf
├── Topic 2.pdf
└── Markdown AI\
    ├── Topic 1.md
    └── Topic 2.md
```

- **Per-folder switch:** A folder is considered "activated" when it contains a `Markdown AI` or `Markdown IA` subfolder (case-, space-, and hyphen-insensitive).
- **Local scope:** Each `Markdown AI` subfolder covers only the PDFs at the same directory level (it does not recurse into subfolders containing other PDFs).
- **Exact matching:** `Topic 1.pdf` pairs with `Markdown AI\Topic 1.md` (Unicode `NFC` normalization + case-insensitive comparison).
- **Safe by default:**
  - `.md` files with no matching PDF are reported as orphans and are **never deleted**.
  - Overwriting an existing `.md` keeps a backup copy (`.md.bak`).
  - Cloud-only files (*OneDrive `OFFLINE` placeholders*) are detected without opening them to avoid forced downloads or stalls.

---

## Getting Started

### 1. System Requirements

- **Python 3.13** (or newer).
- **Python dependencies:**
  ```powershell
  pip install -r requirements.txt
  ```
  > `pymupdf` (≥ 2.0) speeds up metadata reading, vector element detection, page rendering, and exam highlight extraction. Without it, audits fall back to `pdfinfo`. See the [License](#license) section for `pymupdf` licensing terms.
- **External tools** (on system `PATH`):
  - **Poppler** (`pdftotext`, `pdfinfo`, `pdftoppm`): text extraction and page rendering.
  - **Tesseract OCR** (`tesseract` with `spa` and `eng` data): optical character recognition for scanned pages without a text layer.
  ```powershell
  winget install --source winget -e --id oschwartz10612.Poppler
  winget install --source winget -e --id UB-Mannheim.TesseractOCR
  ```

### 2. Conversion Skill and Visual Subagent

The engine relies on the scripts in the `pdf-a-markdown` skill and the visual subagent template:

1. **Conversion skill (`pdf-a-markdown`):**
   The canonical copy is versioned in `skills\pdf-a-markdown` in this repo (with `scripts/preparar_pdf.py`, `scripts/ensamblar_md.py`, and `scripts/verificar_cobertura.py`). Resolution order: `PDF2MD_SKILL` → `"skill_pdf"` in `config.json` → `skills\pdf-a-markdown` in this repo → `%USERPROFILE%\.config\opencode\skills\pdf-a-markdown`.
   To also use it from **Codex** and **Antigravity**, install it with Windows directory junctions (one shared copy):
   ```powershell
   .\skills\instalar.ps1
   ```
   See `skills\README.md` for details.
2. **Visual subagent (`pdf-visual`):**
   Copy the template included in the repo to your OpenCode configuration:
   ```powershell
   New-Item -ItemType Directory -Force "$env:USERPROFILE\.config\opencode\agents" | Out-Null
   Copy-Item "agents\pdf-visual.md" "$env:USERPROFILE\.config\opencode\agents\pdf-visual.md"
   ```

### 3. Configuration (`config.json`)

Copy `config.example.json` to `config.json` in the repository root and edit `raices` to point to your own folders (`config.json` is ignored by Git so personal paths are never committed):

```powershell
Copy-Item config.example.json config.json
```

```json
{
  "raices": {
    "NOTES": "C:\\path\\to\\your\\notes",
    "TERM-1": "C:\\path\\to\\your\\notes\\Term-1"
  },
  "carpeta_markdown": "^\\s*markdown[\\s_-]*(ai|ia)\\s*$",
  "nombre_markdown_nuevo": "Markdown AI",
  "cola": "pendientes.txt",
  "profundidad_max": 8,
  "ignorar": ["~$*", "*.partial", "*.crdownload", "*.tmp"],
  "informes": "%LOCALAPPDATA%\\pdf2md\\informes",
  "trabajo": "%LOCALAPPDATA%\\pdf2md\\trabajo",
  "conversion": {
    "modelo_visual": "opencode/nemotron-3.5-super-vl-free",
    "bloques_paginas": 40,
    "sobrescribir_con_bak": true,
    "preparar_en_paralelo": 2
  }
}
```

> Audit reports and temporary working folders are stored in `%LOCALAPPDATA%\pdf2md\`, outside OneDrive, to avoid cluttering or syncing intermediate files.

### 4. Verify the Setup

Check that tools, paths, the skill, and the visual agent are properly configured:

```powershell
python sincronizar.py --diagnostico
```

---

## Workflows and Usage

> CLI flags (`--lote`, `--publicar`, `--auditar`, etc.) and `config.json` keys keep their original Spanish names to stay backwards-compatible with existing scripts and tests.

### Quick Batch Flow (`--lote` + `--publicar`)

Prepare all genuinely pending PDFs under a root (or subfolder), automatically publish text-only PDFs, and stage the ones that need visual transcription:

```powershell
# Dry-run preview without writing
python sincronizar.py --lote TERM-1 --carpeta "Game Theory" --seco

# Prepare batch (returns paths, working folder, archivos_revisar, and modo_visual_directo)
python sincronizar.py --lote TERM-1 --limite 5 --json

# After writing visuales.md (or visuales-01.md, visuales-02.md…), publish all ready items
python sincronizar.py --publicar --todos
# If failure is only due to truncated OCR (while keeping strict lint):
python sincronizar.py --publicar --todos --ignorar-cobertura
```

### A. Audit and Discovery (Read-Only)

Inspect a root without modifying any files:

```powershell
# Audit activated folders (prints table and saves report to %LOCALAPPDATA%\pdf2md\informes)
python sincronizar.py --auditar TERM-1

# List all pending PDFs, including folders without a Markdown AI subfolder (SIN_CARPETA)
python sincronizar.py --nuevos TERM-1
python sincronizar.py --nuevos TERM-1 --carpeta "Game Theory"

# Write convertible PDFs to pendientes.txt
python sincronizar.py --nuevos TERM-1 --escribir
```

### B. Explicit Queue Conversion (`pendientes.txt`)

Running `--nuevos --escribir` generates `pendientes.txt` with one path per line (`#` for comments). Edit it to keep only the files you want to process.

- **Option 1 — Text-only (Phase 1):**
  ```powershell
  # Preview the execution plan without writing
  python sincronizar.py --pendientes

  # Run conversion (creates Markdown AI subfolder if missing)
  python sincronizar.py --pendientes --ejecutar
  ```

- **Option 2 — Full Flow with Visual Pages (Deterministic Phase 2):**
  1. **Prepare the queue:** extracts the text draft and renders pages with figures or tables.
     ```powershell
     python sincronizar.py --preparar
     ```
     - Text-only PDFs are assembled, verified, and published immediately.
     - PDFs with visual pages remain in `preparado` state with `revisar.md` (automatically split into chunks if above `bloques_paginas`).
  2. **Transcribe visual pages:** write `visuales.md` (or chunked `visuales-01.md`, `visuales-02.md`…, natively supported during assembly/publishing) in each listed working folder, or invoke the `pdf-visual` subagent. Check progress with:
     ```powershell
     python sincronizar.py --estado
     ```
  3. **Publish and verify:** assembles the final Markdown, runs the deterministic linter (Mermaid blocks, table column symmetry, residual markers), checks word coverage against the original PDF, saves a `.bak` backup if needed, and records the run:
     ```powershell
     python sincronizar.py --publicar "C:\path\to\Topic 3.pdf"
     python sincronizar.py --publicar --todos
     python sincronizar.py --publicar --todos --ignorar-cobertura
     ```

### C. Direct Sync and Multiple-Choice Exams

Synchronize folders that **already have** a `Markdown AI` subfolder:

```powershell
# Convert pending text PDFs in a specific folder
python sincronizar.py --sincronizar TERM-1 --carpeta "Midterms"

# Multiple-choice exams with yellow-highlighted answers (deterministic answer-key extraction without vision)
python sincronizar.py --sincronizar TERM-1 --carpeta "Midterms" --clave

# Dry run (no writes)
python sincronizar.py --sincronizar TERM-1 --carpeta "Midterms" --seco
```

### Additional Flags and Commands

| Flag | Description |
|---|---|
| `--referencia PDF...` | Generates a lightweight reference `.md` sheet (with a page-by-page index) for heavily visual PDFs. Creates `Markdown AI\` if missing. |
| `--motivo TEXT` | With `--referencia`: reason/note included in the reference sheet. |
| `--todos` | With `--publicar`: publish all PDFs in `fase2.json` whose `visuales*.md` is ready. |
| `--carpeta FILTER` | Filter folders whose path contains the given text (accent- and case-insensitive). |
| `--limite N` | Process at most `N` PDFs in the current run (`N >= 0`). |
| `--profundidad N` | Limit maximum directory recursion depth under a root (`N >= 0`). |
| `--seco` | Dry run: print planned actions without writing changes. |
| `--clave` | Extract yellow-highlighted answer boxes into a `## Clave de respuestas` section (requires `pymupdf`). |
| `--json` | Emit structured JSON output (in `--auditar --json`, the `Informe:` path is written to `stderr`). |
| `--sin-paginas` | With `--auditar`: skip opening PDFs to count pages (faster). |
| `--sin-informe` | With `--auditar`: print output only without saving a report file. |
| `--ignorar-cobertura` | With `--publicar`: bypass text coverage failure (useful for truncated OCR) while keeping strict lint enabled. |

---

## PDF States

| State | Meaning |
|---|---|
| `OK` | The `.md` exists, is non-empty, has no `<!-- REVISAR` markers, and is treated as up to date even if the PDF has a newer timestamp (it may have been generated from the `.md`; never reconverted). |
| `SIN_CARPETA` | The folder contains PDFs but does not yet have a `Markdown AI` subfolder (shown by `--nuevos`). |
| `FALTA` | The folder is activated, but the PDF has no matching `.md` (or it is empty). |
| `REVISAR` | The `.md` exists but still contains a `<!-- REVISAR` marker awaiting visual transcription. |
| `OFFLINE` | The PDF is a OneDrive cloud placeholder not downloaded locally; it is skipped without opening. |
| `CIFRADO` | The PDF requires a password to open. |
| `ERROR` | Read failure, lint validation error, or insufficient text coverage. |

---

## Project Structure

```text
pdf2md-agent\
├── sincronizar.py                  # Backwards-compatible CLI facade over pdf2md/
├── pdf2md\                         # Modular engine package
│   ├── config.py                   # Configuration, paths, atomic I/O, and hooks
│   ├── auditoria.py                # Discovery, auditing, queue, and reporting
│   ├── clave.py                    # Multiple-choice answer-key extraction (--clave)
│   ├── referencia.py               # Lightweight --referencia index sheets
│   ├── lint.py                     # visuales*.md parsing and deterministic linter
│   ├── fase2.py                    # Preparation, batches, publishing, and fase2.json
│   └── cli.py                      # Command-line interface and diagnostics
├── preparar_local.py               # Standalone local mode using pdfplumber
├── config.example.json             # Example configuration template (copy to config.json)
├── requirements.txt                # Python dependencies (pymupdf and optional packages)
├── LICENSE                         # MIT License
├── agents\
│   └── pdf-visual.md               # Visual subagent template for OpenCode
├── skills\
│   ├── instalar.ps1                # Installs/removes skill junctions for Codex, Antigravity, and OpenCode
│   └── pdf-a-markdown\             # Canonical copy of the skill (SKILL.md, references, scripts)
└── tests\                          # Unit test suite (stdlib-only, synthetic temp trees)
    ├── test_auditoria.py           # Discovery, matching, and state priority
    ├── test_cola.py                # Pending discovery and pendientes.txt handling
    ├── test_lint.py                # Deterministic Mermaid, table, and marker linter
    ├── test_fase2.py               # Preparation, signatures, publishing, and fase2.json
    ├── test_ensamblar.py           # Natural-order visuales*.md merging and BOM handling
    ├── test_referencia.py          # Lightweight --referencia sheets
    ├── test_preparar_local.py      # Standalone pdfplumber local mode
    ├── test_preparar_pdf.py        # Extraction, visual detection, and caching
    └── test_verificar_cobertura.py # Text coverage, ligatures, LaTeX, and --json output
```

---

## Tests

The unit test suite uses only the Python standard library and synthetic temporary directory trees (it never opens real PDFs or modifies your notes):

```powershell
# Run the full test suite
python -m unittest discover -s tests -v

# Run specific modules
python -m unittest tests.test_auditoria tests.test_cola tests.test_lint tests.test_fase2 tests.test_ensamblar tests.test_referencia tests.test_preparar_local tests.test_preparar_pdf tests.test_verificar_cobertura -v
```

---

## License

This project is released under the [MIT License](LICENSE).

Note: `pymupdf` (listed in `requirements.txt`) is an **optional** user-installed runtime dependency and is not vendored in this repository; it is governed separately by its own **AGPL-3.0 / commercial** dual license.
