# Scans of cards, passports and registers

A document with a physical size (an ID card, a passport, a visa, a household
register) is filed as an image of the thing itself, not of a sheet with the
thing somewhere on it. Printed at 100 %, the file comes out life-size.

"Booklet" below means anything bound: a passport, and a register such as a
household register.

This is the one place where a Vault file is made again or replaced
(`references/vault.md`, Rules, "Immutable"): the item filed is the same, its
picture changes form or is taken again.

## 1. What is filed

- **One PNG per item**, `<VNS name>.png` (the name `references/vault.md`,
  "VNS", gives it, without the extension): transparent outside the item,
  true size, no page, no margin. No raw scan, no separate sides, and no PDF
  except the `_pages.pdf` below. Cut or convert a copy from the PNG only
  when a site asks for another format.
- **Never retouch the image**: no brightening, sharpening, cleaning or
  redrawing of anything on the item. The only operations are one rotation,
  the crop, making what lies outside the item transparent, and placing a
  card's two sides in one image.
- Names and dates follow `references/vault.md` (VNS) and do not change with
  the format: a card takes the date printed on it (often on the back; none
  printed → the year only), a passport its issue date, a visa the visa's
  issue date.
- File only what the issuer really issued to that person.

| Item | One file holds | Layout and name |
|---|---|---|
| Card (ID, licence, student, employee) | front and back | 0.2 in apart: a portrait card side by side, a landscape card stacked; corners cut round to transparent |
| Passport data page | the open spread | as scanned, upright |
| Visa | the open spread: the visa and the page facing it | as scanned, upright; a spread with two visas is one file, named for the visa the file is kept for |
| Any other spread scanned on its own (a back page, an observations page) | the open spread | as scanned, upright; its own name says what is on it |
| A register that is read spread by spread (a household register) | one spread | `<VNS name>_NN_<what is on it>.png`, numbered in booklet order |

```text
2024-06-01_ID_Doe_Jane_state_id.png
2026-03-15_Passport_Doe_Jane_renewal.png
2026-03-15_Passport_Doe_Jane_renewal_pages.pdf
2025-09-09_Visa_Doe_Jane_example_student.png
2023-05-02_Vital_Doe_John_household_register_01_cover.png
2023-05-02_Vital_Doe_John_household_register_02_head_of_household.png
```

- **A passport scanned as several spreads in one file** (cover,
  observations, stamp pages) stays one PDF named `…_pages.pdf`. Only its
  data page is also filed as the PNG; the other spreads live in the PDF
  alone.
- **A register that is read spread by spread** is split: one PNG per spread,
  and the scan of the whole booklet is trashed. The folder of each person
  named in it links to the spread with their entry.

## 2. Scanning

- On the glass, lossless, at 1200 dpi (the scanner's optical maximum if that
  is lower), with no automatic brightening. A feeder bends a card and a
  phone photo has no true size.
- Cards may lie crooked but must not touch. Fronts and backs are two passes;
  the owner turns them over.
- A booklet lies open and flat, one spread per pass.

## 3. Finishing

- **One rotation**, so the text reads upright, then the crop. No perspective
  correction, no stretch, no resampling to another size.
- **A card** is cropped to its own outline. Most are ID-1 (85.60 x 53.98 mm,
  3.370 x 2.125 in); a card of another size is measured with a ruler first.
  A white card against the scanner's white lid (the background of the scan):
  find the card's edges, the bottom one first, on a copy with stretched
  contrast before cropping.
- **A booklet** keeps everything that belongs to it: cover edge, page stack,
  a sleeve it was scanned in. Where booklet and scanner shadow cannot be told
  apart the shadow stays (a rim of 1-2 mm is normal). The booklet is never
  cut.
- **Check the size, do not trust the tag.** The dpi tag is what makes the
  print life-size. Measure something of known length: a card's outline; a
  machine-readable line, printed at 10 characters per inch (44 characters =
  4.40 in on a passport or a full-size visa); a passport page (ID-3, 125 x
  88 mm); for a register with no standard size, the page width measured on
  the booklet itself. When the tag is off (older scans can be 2-3 % off)
  write the measured value into the tag and leave the pixels alone.

## 4. Converting and replacing what is already filed

- An older PDF or photo of one item is converted to this form: same name,
  new extension. It keeps its pixels: the image is taken out of the PDF at
  its own size, never rendered at another resolution, so it does not get
  sharper.
- A true-size scan of an item replaces an older scan or photo of that item
  without asking.
- Either way the old file goes to the Trash, every link and reference is
  repointed, and each new file gets a filing record with source `in-place`
  and `original` = the old path (`scripts/filing.py record`;
  `references/inbox.md`). A split register gets one record per spread
  (`original`: `old.pdf#p3`).
- A phone photo that cuts the item off, or shows it bent or held in a hand,
  stays as it is until the item is scanned: it cannot be brought to true
  size.
- **A package that was really sent** (to a lawyer, an agency) keeps the files
  as they were sent, as real files inside that package, never as links into
  the Vault: the Vault file may change form later, what was sent may not.
