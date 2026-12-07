# DESIGN.md — AI P图 Atelier

Locked under **Atelier UI (`atelier-ui.skill`)** art-direction workflow.

## 5-Line Brief

```text
Archetype:   brand-flagship (light-table entry) + hairline-editorial studio workspace
Genre:       warm-paper (variant: default — single pure genre, no live switcher)
Dials:       layout_tension=calm · motion_energy=subtle · surface_density=airy
Lock:        canvas #F5EFE6 / ink #2B241E / accent #AF5835 · Fraunces + Lora + LXGW WenKai · hairline-editorial
Signature:   hero = mounted daylight before/after portrait plate · interaction = pull-out darkroom thermal receipt + terracotta ink stamp
```

## Token & WCAG Contrast Contract

Verbatim base token block from `atelier-ui/references/genres/warm-paper.md` (verified via `audit_tokens.py`):

| Role | Token | Value | Notes |
| :--- | :--- | :--- | :--- |
| Canvas | `--bg-canvas` | `#F5EFE6` | Unbleached cotton / warm rice paper |
| Surface | `--bg-surface` | `#EDE4D6` | Soft kraft / linen inset |
| Elevated | `--bg-elevated` | `#FAF6F0` | Warm ivory sheet (receipt, popovers, print mats) |
| Primary Ink | `--ink-primary` | `#2B241E` | Roasted espresso ink (`>= 12:1` on canvas) |
| Secondary Ink | `--ink-secondary` | `#5B5046` | Warm umber (`>= 6.8:1` on canvas) |
| Muted Ink | `--ink-muted` | `#776A5E` | Dried clay caption (`>= 4.5:1` on canvas) |
| Accent | `--accent` | `#AF5835` | WCAG AA calibrated terracotta / burnt sienna |
| Accent Soft | `--accent-soft` | `rgba(175, 88, 53, 0.10)` | Subtle tinted selection & focus wash |
| Accent Ink | `--accent-ink` | `#FAF6F0` | Warm ivory ink on `--accent` (`>= 4.5:1`) |
| Status Sage | `--sage` | `#5A6E58` | Engine-ready indicator (genre-approved earth sage) |
| Hairline | `--border-hairline` | `rgba(43, 36, 30, 0.11)` | Subtle editorial print rules |
| Strong Rule | `--border-strong` | `rgba(43, 36, 30, 0.28)` | Active structural borders & stitched drop frame |

## Typography & Font Loading

- Display: `'Fraunces', 'Newsreader', 'LXGW WenKai', 'Noto Serif SC', serif` (load only used weights: 400/500/400i Latin + 500 `Noto Serif SC` display slice).
- Body: `'Lora', 'Plus Jakarta Sans', 'LXGW WenKai', 'PingFang SC', 'Hiragino Sans GB', 'Microsoft YaHei', sans-serif` (avoids heavy multi-megabyte full CJK body webfonts; graceful fast fallback for mainland China visitors).
- Mono: `'IBM Plex Mono', 'JetBrains Mono', monospace` (`font-variant-numeric: tabular-nums` on every readout, resolution, frame index, timer, and receipt line).
- CJK tracking stays `>= 0.012em`; prose line-height `1.85` constrained to `<= 34em`.

## Motion, Texture & Signature Craft

- Micro paper grain overlay via fixed inline SVG `<feTurbulence>` (`opacity: 0.035`, `mix-blend-mode: multiply`, `pointer-events: none`).
- Signature interactions: **Darkroom Thermal Receipt (`DarkroomReceipt.tsx`)** unfurling from a recessed espresso feed slot with an external SVG sawtooth tear edge, itemized live beauty & AI model logs, CSS barcode, clipboard copy, and a spring-stamped terracotta **「修片留档 · APPROVED」** round ink seal.
- Deliberately omitted: live genre/dark-mode switcher (user selected pure single-genre `warm-paper`), nested rounded white cards ("no card-itis").
- Guarded with `@media (prefers-reduced-motion: reduce)`. Note: the single `requestAnimationFrame` call in `App.tsx` is a one-shot debounced WebGL frame render triggered only when a slider changes, not a continuous animation loop.
