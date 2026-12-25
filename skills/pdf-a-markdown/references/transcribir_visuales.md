# Transcribing Visuals: Common Formats

| Original | Markdown Format |
|---|---|
| Box-and-arrow flow (cycles, processes) | ```` ```mermaid ```` `flowchart LR`, with quoted labels |
| Two categories with examples | Table with one column per category |
| Two-by-two grid (e.g., cross-classification) | Table with row and column headers |
| Pyramid, org chart, hierarchy | Nested list |
| Activity chain | `A → B → C` or Mermaid if it branches |
| Chart with axes | Title, axes with units, curve shape, and annotated values |
| Color or arrow highlights | One sentence stating what each color or arrow means |
| Simple bar/line chart with exact values | ```` ```mermaid ```` `xychart-beta` or textual description with a table |
| Complex formulas and decimal commas | LaTeX (`$...$` / `$$...$$`); wrap decimal commas as `$0{,}5$` |

## Quick Lint Rules
- In `flowchart`/`graph`/`statediagram`: quote any label containing `()`, `[]`, or `{}` (`A["Cost (M €)"]`).
- In Markdown tables: keep the same column count across header, separator, and data rows; escape literal pipes as `\|`.
- Always close ```` ```mermaid ```` blocks and leave no stray `<!-- REVISAR` or `@texto` markers.

## Arrow Direction Example
If payments flow outward from the cash box in the original, write `DI --> P`, not `P --> DI`. Verify every arrow against the render.

## Step Chart Example
> Fixed cost (M €) vs. activity level: 40 M € below 100,000 units; 80 M € between 100,000 and 200,000 units (segment partially obscured in the original); 120 M € above 200,000 units.
