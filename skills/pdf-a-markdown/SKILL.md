---
name: pdf-a-markdown
description: Converts PDFs (notes, slides, books, reports, scans) into faithful Markdown. Use when the user wants to turn a PDF into markdown or .md, transcribe notes or slides, or extract diagrams, schematics, and tables into text format. Omits decorative photos and logos while transcribing informative diagrams and charts. Also triggered by "pdf to markdown", "turn this into md", "transcribe the slides", "convert this folder of PDFs", or "tomd". Do not use to create, fill, merge, or split PDFs.
---

# PDF to Markdown

The scripts extract exact text from the PDF and generate a `borrador.md` with textual pages already converted. The model **only inspects renders of flagged pages (`<!-- REVISAR ... -->`)** and writes their visual transcription; it never manually rewrites normal text pages.

## Scope and Safety

- **Only genuine pending PDFs**: PDFs whose folder **already has** a `Markdown AI`/`Markdown IA` subfolder and lacks a complete matching `.md` (`FALTA` or `REVISAR` states).
- **Never** open OneDrive `OFFLINE` placeholder files or create `Markdown AI` folders on your own. If an existing `.md` has a nearly identical name (e.g., differing by a single dot), warn before reconverting.
- If the current model cannot read images, do not transcribe diagrams blindly: inform the user.

## Visual Transcription Rules

1. **Structure from the render, exact text**: use the extracted text block as a reference for labels, but verify order, hierarchy, and relationships against the render.
2. **Literal fidelity**: preserve the original wording and language; do not summarize or paraphrase.
3. **Omit decoration**: logos, backgrounds, stock photos, and uninformative illustrations are omitted. If the entire page is just text plus decoration, write `@texto`.
4. **Transcribe informative visuals**: diagrams with arrows in ```` ```mermaid ````, tables/matrices in Markdown, linear processes with `→`, charts described with shape and annotated values, simple formulas in plain text (`Stocks = Purchases − Costs`), and complex formulas in LaTeX (`$$...$$`). Consult `references/transcribir_visuales.md` only for complex diagrams.
5. **Verify every arrow** against the render (source → target) and describe meaningful colors. Write `[ilegible]` if something is obscured; never invent values.

## Format for `visuales.md` (or `visuales-01.md`, `visuales-02.md`…)

Write the file directly in the working folder (UTF-8, no console redirection). Include **one entry per REVISAR block** (including `tabla_o_columnas`), headed by `<!-- pág. N -->`:

````markdown
<!-- pág. 12 -->
## Operating Cycle

```mermaid
flowchart LR
  A["Purchases"] --> B["Production"] --> C["Sales"]
```

<!-- pág. 13 -->
@texto
````

- `@texto` keeps the extracted text for that page converted to Markdown.
- Only `visuales.md` and `visuales-N.md` are recognized (read as `utf-8-sig`, natural order; `visuales.md` wins last). Files like `*.bak.md` and `visuales-old.md` are ignored.
- Optional: `encabezados.txt` in the working folder with `## Exact heading` lines to lock heading levels during assembly.
- Open renders (`render\pagina-NNN.png`) in batches of **up to 8 images per turn**.
- If a `tabla_o_columnas` page has no render and is ambiguous, generate it with:
  `pdftoppm -png -r 110 -f <N> -l <N> -singlefile "<pdf>" "<work_dir>\render\pagina-<NNN>"`
- **Strict lint contract** (validated during `--publicar`):
  - Closed Mermaid blocks, first line starting with a valid diagram type (`flowchart`, `graph`, `sequencediagram`, `statediagram-v2`, `xychart-beta`, etc.), and labels containing `()[]{}` wrapped in double quotes (`A["Text (detail)"]`).
  - Same column count across header, separator, and data rows in every table (escape literal `|` as `\|`).
  - Zero leftover `<!-- REVISAR` or `@texto` markers outside code blocks.
  - In LaTeX, wrap decimal commas in braces (`$0{,}5$`).

## Quick Flow with `pdf2md-agent` (recommended)

From `<path-to-pdf2md-agent>`:

```powershell
# 1. Detect genuinely pending PDFs and prepare in parallel (text-only publishes automatically)
python sincronizar.py --lote TERM-1 --json
# Filters: --carpeta "Name"  --limite N  --seco (dry-run preview)
```

2. For each PDF in `preparado`, read `revisar.md` (split into chunks of ≤40 pages as `revisar-01.md`… per `bloques_paginas`; `borrador.md` is not split) and its renders (`render\pagina-NNN.png`, up to 8 per turn), and write `visuales.md` or `visuales-01.md` / `visuales-02.md` in its working folder (no manual merge needed).
3. Publish (assembles, runs strict lint, verifies coverage, and keeps `.bak`):

```powershell
python sincronizar.py --publicar --todos
# Or a single PDF: python sincronizar.py --publicar "<path-to.pdf>"
# If failure is only due to truncated OCR (keeping strict lint): add --ignorar-cobertura
```

## Standalone Flow (single PDF outside `config.json` roots)

The same `$skill` works across all three agents linked by `skills\instalar.ps1`:

```powershell
$env:PYTHONIOENCODING = "utf-8"
$skill   = "<path-to-pdf2md-agent>\skills\pdf-a-markdown"  # or ~\.agents\skills\pdf-a-markdown / ~\.codex\skills\pdf-a-markdown
$pdf     = "<path-to.pdf>"
$trabajo = Join-Path $env:TEMP "pdf-a-markdown\$([IO.Path]::GetFileNameWithoutExtension($pdf))"
$salida  = "<pdf folder>\Markdown AI\$([IO.Path]::GetFileNameWithoutExtension($pdf)).md"

# 1. Prepare (uses cache if present; --forzar regenerates; --sin-plantilla if real titles are stripped)
python "$skill\scripts\preparar_pdf.py" "$pdf" "$trabajo"

# 2. Inspect chunks (≤40 pages), view renders, and write visuales.md (and encabezados.txt if needed)

# 3. Assemble (0=OK, 1=REVISAR blocks remain)
python "$skill\scripts\ensamblar_md.py" "$trabajo" "$salida"

# 4. Verify coverage (0=OK, 1=coverage/numbers/fences issues, 2=no text layer; supports --json)
python "$skill\scripts\verificar_cobertura.py" "$pdf" "$salida" --trabajo "$trabajo"
```

## Delivery

Report the `.md` output path, pages converted, omitted image types, `[ilegible]` marks, and verification result. For batches, deliver a summary table (count PDFs without a Markdown folder separately on one line as "out of scope").
