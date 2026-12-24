# Images in Markdown

`![alt](src)` cannot set a size. Use `<img>`:

```html
<img src="./assets/screenshot.png" width="600" alt="Settings page" />
```

- Set `width` only, never `height`.
- Always give `alt`.
- Relative paths to the unit's own assets.

## Widths

| Content | `width` |
|---------|---------|
| Screenshots, UI | 600 |
| Diagrams, flowcharts | 800 or `100%` |
| Photos, evidence | 400–500 |
| Scanned documents | 600 |
| Thumbnails, icons | 100–200 |

## Side by side

Use a table; keep a row under ~900 px.

| Per row | Each |
|---------|------|
| 2 | 350 |
| 3 | 280 |
| 4 | 200 |

```html
<table><tr>
<td><img src="before.jpg" width="350" alt="Before" /><br/><sub>Before</sub></td>
<td><img src="after.jpg" width="350" alt="After" /><br/><sub>After</sub></td>
</tr></table>
```

A 2×2 grid is two `<tr>` rows of two cells.

## Large optional images

```html
<details>
<summary>View full diagram</summary>
<img src="./assets/diagram.png" width="100%" alt="Architecture" />
</details>
```

## Captions

`<br/><sub>Figure 1: …</sub>` under the image; `<em>` for a more prominent
caption.

## Which pattern

| Situation | Pattern |
|-----------|---------|
| One reference image | Single `<img>` |
| Before / after | 2-column table |
| Several related items | 3-column table |
| Step-by-step | One image per step, stacked |
| Big, optional | `<details>` |
| Gallery | 2×2 or 3-column grid |
