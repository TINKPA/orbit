# Multi-format books

When a book exists as the original PDF plus converted versions (Markdown or
LaTeX chapters), keep all formats in one folder.

```text
30_Resources/Books/
└── Author_ShortTitle_Year/
    ├── _source.pdf
    ├── ch01_introduction.md
    ├── ch02_attention.md
    └── ch03_training.tex
```

1. One folder per book; every format inside it.
2. The original is `_source.pdf`; the underscore sorts it first and marks it
   as the origin.
3. Chapters are `chNN_description.{md,tex}`, zero-padded.
4. A single-format book stays a single file; create the folder only when a
   second format appears.
5. Converted text is still external material: it lives in `30_Resources/`
   (or a unit's reference folder), never among your own drafts.
