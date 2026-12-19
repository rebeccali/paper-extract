# paper-extract

Pull the text, figures and tables out of academic PDFs, on your own machine, into a SQLite database and a folder of PNGs.

- **Text:** one clean Markdown string per page, in reading order, with LaTeX math and real tables, from [Marker](https://github.com/datalab-to/marker). Scanned papers are OCR'd.
- **Figures and tables:** each one cropped from the PDF at 200 DPI *with its caption included*, labeled (`Figure 3`, `Table 1`), with the caption text, page and box. Tables also come out as Markdown.
- **Local:** no API keys, no uploads. Models download once from Hugging Face, then everything runs offline on the CPU or Apple GPU.
- **Built for a slow trickle of papers:** the default is the accurate mode, at about 1.5–2 minutes a paper, because one paper a day doesn't need speed.

It's a standalone tool. Its database uses the same schema as the extraction stage of a larger reading pipeline, so another program can read the results directly (see [Output](#output)).

![Figure and table gallery](docs/screenshots/gallery.png)

## Install

Needs Python 3.10+ (tested on 3.12, macOS 26 on an M4 Mac mini with 16 GB).

```bash
git clone https://github.com/rebeccali/paper-extract
```

```bash
cd paper-extract && uv venv && uv pip install -e .
```

(Or `python -m venv .venv && .venv/bin/pip install -e .`.) The install is about 500 MB.

The default **balanced** mode also needs `llama-server` from [llama.cpp](https://github.com/ggml-org/llama.cpp) on your `PATH`; Marker starts it locally to run its vision model:

```bash
brew install llama.cpp
```

On Linux, install llama.cpp from your package manager or its releases. The fast mode doesn't need it.

## Use

```bash
paper-extract run ~/papers
```

That extracts every PDF in the folder (or pass individual files) into `./extracted/`. Run it again and it only processes PDFs that are new or changed, so it's safe to put in a daily cron job.

```bash
paper-extract view --serve
```

Builds a review site and serves it at http://127.0.0.1:8765/: an index of papers with their checks, a page-by-page view (page image, extracted text, figures), and a gallery of every figure and table.

![Index of extracted papers](docs/screenshots/index.png)

| Command | What it does |
|---|---|
| `run PDF_OR_FOLDER... [--mode balanced\|fast] [--force]` | Extract text and figures. Skips papers already done in that mode. |
| `view [--serve [PORT]]` | Build the review site in `extracted/site/`, and optionally serve it. |
| `figures` | Redo page text and figures from saved Marker output, without loading any model (seconds per paper). Useful after upgrading paper-extract. |
| `status` | List papers, their status and figure counts. |
| `check` | Check the database and image files for consistency; exits non-zero on problems. |

`--root DIR` (before the command) picks the output folder; `$PAPER_EXTRACT_ROOT` sets the default.

### Fast or balanced

Choose the mode when you start a run with `--mode`, or set `PAPER_EXTRACT_MODE=fast` once. **Balanced is the default and the recommended mode.** Fast is for bulk backfills or machines without llama.cpp.

```bash
paper-extract run --mode fast ~/papers
```

| | **balanced** (default) | **fast** |
|---|---|---|
| What runs | Marker's small layout and OCR models, plus the Surya 2.5 vision model (1.3 GB) on tables, math and scanned pages | Marker's small models only (about 120 MB) |
| Time per paper | 50–160 s | 2–6 s, plus about 25 s to load models once per run |
| Peak memory | about 4–4.5 GB, counting the model server | about 2.3 GB |
| Figures and tables found (36 in the test set) | **35** | 29, plus one false table |
| Tables | Columns split correctly, bold kept | Merged columns more often |
| Scanned papers | Cleaner OCR (fixes misread words and symbols) | More OCR errors |

Measured on an M4 Mac mini (16 GB) with 8 papers of 6–23 pages: arXiv preprints, journal articles with tables, long lecture notes and a scanned 1988 paper. In balanced mode the model server starts once per run and stops when the run ends. Switching modes re-extracts papers that were done in the other mode, and the `extraction_runs.extractor` column records which mode produced each paper.

## How it works

![Page view: the page, its extracted text, and its figures](docs/screenshots/page-view.png)

![A page with a table: the table as text, and its crop](docs/screenshots/table-view.png)

**Text.** Marker reads each PDF once and returns both paginated Markdown and a JSON tree of blocks with boxes. Page text comes from the Markdown, with figure captions and image links removed (captions live with their figures). Pages with no text layer are marked `ocr = 1`.

**Figures and tables.**

1. **Detect:** Marker's JSON marks figures, pictures, diagrams, charts and tables, and usually links a caption to each.
2. **Find captions Marker missed:** any text block that starts with a label (`Figure 3`, `FIG. 3`, `Fig. 0.1`, `Table 2`, `Extended Data Fig. 1`, `Supplementary Table S1`) in Marker's blocks or in the PDF's own text layer is a caption. A label on its own line is joined to the text below it.
3. **Fit caption boxes:** a caption box is trimmed to the caption's own font size, which drops body text that Marker merged into it, and extended to a continuation set in the next column.
4. **Match:** each uncaptioned figure takes the nearest unused caption in the same column.
5. **Fallback:** a caption with no figure gets the images and vector drawings in its column between it and the nearest paragraph, heading, title or other caption. Text lying on a figure (axis labels, legends) doesn't count as a paragraph, and running headers are excluded.
6. **Grow:** Marker sometimes boxes only part of a vector figure, such as its axis labels. Each captioned figure is grown with the same search, so the side away from the caption isn't cut either.
7. **Crop:** the figure's box plus its caption's box, with a 4 pt margin, rendered at 200 DPI. Including the caption means the caption side of a figure (below figures, above tables) never gets clipped.
8. **Filter and check:** small uncaptioned images (logos) and uncaptioned "tables" (often equations or algorithms) are dropped. The highest figure and table numbers mentioned in the text are compared with what was found, and gaps are flagged in `qa.json` and the review site.

## Output

```
extracted/
  extract.db                      SQLite: papers, extraction_runs, pages, figures
  figures/<paper_id>/<figure_id>.png
  marker/<paper_id>.md / .json    raw Marker output, reused by `figures`
  qa.json                         per-paper figure checks
  site/                           review site (from `view`)
```

`paper_id` is the PDF's file name, made URL-safe. `figure_id` is `<paper_id>-p<page>-<n>`, numbered in reading order on each page.

| Table | Columns |
|---|---|
| `papers` | `paper_id`, `title`, `authors` (JSON list), `pdf_path`, `pdf_sha256`, `updated_at`, plus `citekey`, `year`, `doi` left for other tools |
| `extraction_runs` | `paper_id`, `pdf_sha256`, `extractor` (`paper-extract/marker-balanced` or `-fast`), `extractor_version`, `status` (`ok` or `failed`), `error`, `page_count`, `started_at`, `finished_at` |
| `pages` | `paper_id`, `page` (1-based), `label` (printed page number, if any), `text` (Markdown, NFC), `ocr` (1 if the page had no text layer) |
| `figures` | `figure_id`, `paper_id`, `page`, `kind` (`figure` or `table`), `label`, `caption`, `image_path` (relative to the root), `bbox`, `table_text` (Markdown, tables only) |

`bbox` is `[x0, y0, x1, y1]` in PDF points from the page's top-left corner, and covers the figure *and* its caption: exactly the region in the PNG. Each paper is written in one short transaction, so readers never see half a paper, and a paper that fails gets a `failed` row without stopping the others. `PRAGMA user_version` is 1.

To find every figure mentioning a word:

```bash
sqlite3 extracted/extract.db "SELECT figure_id, label FROM figures WHERE caption LIKE '%entropy%'"
```

## Known limitations

- **Side-by-side figures** with separate captions can come out as one crop when Marker sees them as one figure. The check flags the missing figure.
- **The side opposite the caption** (a figure's top, a table's bottom) comes from Marker's box plus the growth step. It can still be clipped when a figure's parts are far apart, or when a figure sits directly under text that isn't a paragraph.
- **Text inside figures** (axis labels, legends) can show up in the page text when Marker reads it as prose.
- **Figure order** on a page is approximate for figures found by the fallback.
- **Scanned papers** get text but no figures: the figure step relies on Marker's layout plus the PDF's text layer for captions.
- **Fast mode** finds fewer figures and occasionally calls a map or legend a table.

## Try it

`examples/make_sample.py` draws a small two-column paper with two figures, a table and an equation (`examples/sample.pdf`, included):

```bash
paper-extract --root /tmp/pe run examples/sample.pdf && paper-extract --root /tmp/pe view --serve
```

## Credits and licences

- [Marker](https://github.com/datalab-to/marker) (Apache-2.0 code) does the layout, OCR and text. Its model weights are under a modified OpenRAIL-M licence: free for research, personal use, and startups under $5M in funding or revenue. See [Marker's commercial usage notes](https://github.com/datalab-to/marker#commercial-usage) for anything beyond that.
- [PyMuPDF](https://github.com/pymupdf/PyMuPDF) (AGPL-3.0) reads the PDFs and renders the crops, so paper-extract is licensed **AGPL-3.0-or-later** (see `LICENSE`).
- The screenshots show `examples/sample.pdf` and Jankowska et al. (2026), "Impact on oysters in first-of-its-kind field trial of marine Enhanced Rock Weathering (mERW) with olivine as carbon dioxide removal (CDR) strategy", *Frontiers in Climate* 8:1851765, [doi:10.3389/fclim.2026.1851765](https://doi.org/10.3389/fclim.2026.1851765), used under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
