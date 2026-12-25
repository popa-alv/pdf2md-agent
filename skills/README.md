# skills

Repository skills folder in **Agent Skills** format (`SKILL.md` + resources). The canonical copy lives here and agents consume it through links, preventing version drift.

> **Platform note:** `instalar.ps1` uses Windows PowerShell directory junctions.

```text
skills\
  instalar.ps1            # installs/removes links to the skill (Windows)
  pdf-a-markdown\
    SKILL.md              # instructions (name/description front matter + workflow)
    references\
      transcribir_visuales.md
    scripts\
      preparar_pdf.py     # extracts text, detects visuals, and renders pages
      ensamblar_md.py     # replaces REVISAR blocks and writes the final .md
      verificar_cobertura.py
```

## Installation

```powershell
cd <path-to-pdf2md-agent>
.\skills\instalar.ps1
```

Creates a directory *junction* pointing to `skills\pdf-a-markdown` at:

| Agent | Path |
|---|---|
| Codex | `%USERPROFILE%\.codex\skills\pdf-a-markdown` |
| Antigravity (and other *Agent Skills*-compatible agents) | `%USERPROFILE%\.agents\skills\pdf-a-markdown` |
| OpenCode | `%USERPROFILE%\.config\opencode\skills\pdf-a-markdown` |

Options (flags keep their original Spanish names):

```powershell
.\skills\instalar.ps1 -Forzar    # replace existing entry (saves .bak of a real directory)
.\skills\instalar.ps1 -Copiar    # copy instead of linking
.\skills\instalar.ps1 -Quitar    # uninstall (does not delete the skill from the repo)
```

Directory *junctions* do not require administrator privileges. After editing `SKILL.md` or the scripts here, all three agents see the change immediately without reinstalling.

## Usage

- **Codex:** open this repo (reads `AGENTS.md`) or type `$pdf-a-markdown`; natural language like "convert this PDF to markdown" also works.
- **Antigravity:** the skill appears in the project/user skills list; invoke it by name or ask to convert a PDF to Markdown.
- **OpenCode:** `/pdf-a-markdown`, or request conversion in natural language.

The skill resolves its own script path (`$skill`), so the same `SKILL.md` works across all three agents. The only OpenCode-specific section is subagent delegation, which is marked optional.

## Requirements

`python` (3.13) with optional `pymupdf` and `pdfplumber`, plus `pdftotext`, `pdfinfo`, `pdftoppm`, and `tesseract` on `PATH`. To verify:

```powershell
python sincronizar.py --diagnostico
```

This is not a packaged library: there is no build or installation step. The `.py` scripts run directly.
