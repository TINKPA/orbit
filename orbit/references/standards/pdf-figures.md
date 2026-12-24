# Extracting figures from a PDF

Pull a specific figure out of a PDF (textbook, paper) and embed it in LaTeX
or Markdown. Uses MinerU (`mineru` CLI); any layout-aware extractor with
page ranges works the same way.

## 1. Find the page index

Printed page numbers differ from PDF page indices because of front matter.
Open one known page to get the offset.

```text
offset      = PDF page showing printed page N  -  N
PDF page    = printed page + offset
MinerU page = PDF page - 1        (0-indexed)
```

Record the offset per book in the unit's notes so you only calibrate once.

## 2. Extract

```bash
mineru -p <book.pdf> -o <tmp_dir> -s <first0> -e <last0> -d mps
```

| Flag | Meaning |
|------|---------|
| `-p` | Input PDF |
| `-o` | Output directory |
| `-s`, `-e` | First / last page, 0-indexed |
| `-d` | Device: `mps` (Apple Silicon), `cuda`, `cpu` |
| `-m ocr` | Force OCR for scanned PDFs |

Output: `<tmp_dir>/<pdf_name>/auto/` with `<pdf_name>.md` (image references),
`images/<hash>.jpg`, a layout-overlay PDF and a JSON dump.

Several figures: one run per page range, each with its own `-o`, run in
parallel (`&` … `wait`).

## 3. Pick and name

Read the generated `.md` to find the target image, look at it, then copy it
to the unit as `figures/fig_<chapter>_<number>.jpg`.

## 4. Embed

```latex
\begin{center}
\includegraphics[width=0.7\textwidth]{figures/fig_1_19.jpg}\\[0.3em]
\small\textit{Figure 1.19: Caption}
\end{center}
```

`0.7\textwidth` for full diagrams, `0.5\textwidth` for small ones. Place it
right after the text that refers to it. For Markdown see `markdown-images.md`.

## 5. Clean up

`mv <tmp_dir> ~/.Trash/`. Keep only the named figures.

## Troubleshooting

| Problem | Fix |
|---------|-----|
| Wrong page | Recalibrate the offset on a known page |
| No images | Page is vector-only; try `-m ocr` |
| Low quality | MinerU copies embedded rasters; quality is the PDF's |
| Several figures on a page | All are extracted; pick from `images/` |
