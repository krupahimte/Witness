---
name: Witness
description: A quiet instrument panel in deep water; every investigation reads as a case file, answer first.
colors:
  surface-deep: "#011d1c"
  surface: "#012624"
  surface-raised: "#003734"
  hair: "rgba(255,255,255,0.10)"
  hair-strong: "rgba(255,255,255,0.22)"
  text-head: "#ffffff"
  text: "#edfffe"
  text-2: "#bbc7c6"
  stat: "#fde9ff"
  focus: "#cbfffc"
  alarm: "#ff8f80"
  infra: "#f2c14e"
  unknown: "#c5cdda"
  calm: "#8ee3cf"
  alarm-tint: "rgba(255,143,128,0.10)"
  calm-tint: "rgba(142,227,207,0.08)"
  on-light: "#011d1c"
  flash: "#0b4c47"
  placeholder: "#8fa3a1"
  gradient-start: "#cbfffc"
  gradient-mid: "#fffdfa"
  gradient-end: "#fad1ff"
typography:
  verdict:
    fontFamily: "Inter, ui-sans-serif, system-ui, -apple-system, Segoe UI, Roboto, sans-serif"
    fontSize: "40px"
    fontWeight: 500
    lineHeight: 1
    letterSpacing: "0.08em"
  headline:
    fontFamily: "Inter, ui-sans-serif, system-ui, -apple-system, Segoe UI, Roboto, sans-serif"
    fontSize: "28px"
    fontWeight: 500
    lineHeight: 1.2
    letterSpacing: "-0.02em"
  stat:
    fontFamily: "Inter, ui-sans-serif, system-ui, -apple-system, Segoe UI, Roboto, sans-serif"
    fontSize: "32px"
    fontWeight: 500
    lineHeight: 1
    letterSpacing: "-0.02em"
    fontFeature: "tnum"
  label:
    fontFamily: "Inter, ui-sans-serif, system-ui, -apple-system, Segoe UI, Roboto, sans-serif"
    fontSize: "12px"
    fontWeight: 500
    lineHeight: 1.4
    letterSpacing: "0.12em"
  body:
    fontFamily: "Inter, ui-sans-serif, system-ui, -apple-system, Segoe UI, Roboto, sans-serif"
    fontSize: "16px"
    fontWeight: 400
    lineHeight: 1.5
    fontFeature: "tnum"
  lead:
    fontFamily: "Inter, ui-sans-serif, system-ui, -apple-system, Segoe UI, Roboto, sans-serif"
    fontSize: "17px"
    fontWeight: 400
    lineHeight: 1.5
  body-phone:
    fontFamily: "Inter, ui-sans-serif, system-ui, -apple-system, Segoe UI, Roboto, sans-serif"
    fontSize: "15px"
    fontWeight: 400
    lineHeight: 1.5
  small:
    fontFamily: "Inter, ui-sans-serif, system-ui, -apple-system, Segoe UI, Roboto, sans-serif"
    fontSize: "14px"
    fontWeight: 400
    lineHeight: 1.5
  headline-phone:
    fontFamily: "Inter, ui-sans-serif, system-ui, -apple-system, Segoe UI, Roboto, sans-serif"
    fontSize: "20px"
    fontWeight: 500
    lineHeight: 1.2
  stat-small:
    fontFamily: "Inter, ui-sans-serif, system-ui, -apple-system, Segoe UI, Roboto, sans-serif"
    fontSize: "22px"
    fontWeight: 500
    lineHeight: 1
  stat-medium:
    fontFamily: "Inter, ui-sans-serif, system-ui, -apple-system, Segoe UI, Roboto, sans-serif"
    fontSize: "26px"
    fontWeight: 500
    lineHeight: 1
  table:
    fontFamily: "Inter, ui-sans-serif, system-ui, -apple-system, Segoe UI, Roboto, sans-serif"
    fontSize: "13px"
    fontWeight: 400
    lineHeight: 1.5
  mono:
    fontFamily: "JetBrains Mono, ui-monospace, Consolas, monospace"
    fontSize: "12px"
    fontWeight: 400
    lineHeight: 1.6
rounded:
  tick: "2px"
  small: "6px"
  card: "16px"
spacing:
  cell: "6px 10px"
  card-pad: "32px"
  card-pad-phone: "18px"
  section-gap: "48px"
  section-gap-phone: "28px"
  page-x: "48px"
components:
  card:
    backgroundColor: "{colors.surface-raised}"
    rounded: "{rounded.card}"
    padding: "{spacing.card-pad}"
  rail:
    backgroundColor: "{colors.surface-deep}"
    textColor: "{colors.text-2}"
  verdict-chip:
    textColor: "semantic state colour"
    rounded: "{rounded.small}"
    padding: "5px 9px 5px 7px"
  button:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.text-head}"
    rounded: "{rounded.small}"
    padding: "12px 18px"
  button-primary:
    backgroundColor: "linear-gradient(90deg,#cbfffc 0%,#edfffe 26%,#fffdfa 48%,#fad1ff 89%)"
    textColor: "{colors.on-light}"
    rounded: "{rounded.small}"
    padding: "12px 18px"
  command-block:
    backgroundColor: "{colors.surface-deep}"
    textColor: "{colors.text}"
    typography: "{typography.mono}"
    rounded: "{rounded.small}"
  score-mark:
    rounded: "{rounded.small}"
    size: "28px"
  total-cell:
    textColor: "{colors.stat}"
    typography: "{typography.stat}"
---

# Design System: Witness

## Overview

**Creative North Star: "The Case File, Underwater"**

Witness is a quiet instrument panel in deep water. A dark teal surface stack (deep, canvas,
raised) gives depth by tone alone; there are no shadows. Every investigation reads as a case
file in a fixed order, at every width: **Answer → Proof → Decision → How Witness got here →
Receipts.** The answer (the verdict word, the rule that issued it, the action and the reason)
always comes first; the proof (the line score: failing commit against last good commit, one
drawn mark per rerun, per axis) follows directly under it.

The system is spacious between sections and compact inside tables. One type family carries
everything except strings a person would copy. Colour is rationed: mist and silver text on teal,
pale pink only for the few big numbers a person compares, and one documented exception for
verdict and safety states.

**Key Characteristics:**
- Answer first, then proof. The line score is the proof, not the headline.
- Teal surface stack for depth; hairline rules; 16px cards, 6px small parts; no shadows.
- One family (Inter where installed, else the system UI face), weights 400 and 500 only.
- Uppercase tracked labels name sections and carry the verdict word; there are no eyebrows above headings.
- Semantic colour only for verdict and safety states, always with a word and a glyph.
- One gradient button at most per page, for its primary action.
- No canvas, no particles, no JS-dependent visuals; one CSS-only glow behind the list header.

Inspiration: a private style reference describing a dark-teal "instrument panel" visual
language. Only its palette, type behaviour and spacing were borrowed; never its name, logo,
wordmark or decorative imagery.

## Colors

### Surfaces
- **Deep** `#011d1c`: the rail, and recessed wells (commands, run output, diffs, form inputs).
- **Canvas** `#012624`: the page.
- **Raised** `#003734`: every card.
- **Hairlines** white at 10% (rules) and 22% (table heads, chip borders). Non-text.

### Text
- **Heading** `#ffffff`: headings, active navigation, values that must stand out.
- **Body** `#edfffe`: sentences and table cells.
- **Secondary** `#bbc7c6`: labels, notes, inactive navigation, units.
- **Stat** `#fde9ff`: big compared numbers only (rerun totals, the suspect score, reruns per row in the list, days to expiry), and the evidence dot. Never body text.
- `#707777` is never used for text (it fails AA on every surface).

### The semantic-state exception
The palette is otherwise rationed; verdict and safety states are the one exception, because a
person must tell them apart at a glance. Each state colour appears **only next to its word and a
drawn glyph**, never alone.

| State | Colour | Glyph | Used for |
|---|---|---|---|
| Regression, denied, chain broken, failed the same way | Alarm `#ff8f80` | ✕ in a square (verdict), ⊘ (denied), ✕ (mark) | alarming states |
| Infra, failed differently, expiring soon, skipped axis | Infra `#f2c14e` | plug (verdict), △ (mark) | distinct, cautionary |
| Unknown, no verdict, running, failed-not-compared | Unknown `#c5cdda` | ? in a circle (verdict), ? (mark) | neutral: unknown is a legitimate outcome |
| Flake, allowed, chain intact, passed, diff `+` | Calm `#8ee3cf` | two waves (verdict), ✓ (allowed), ● (mark) | calm |

Tints (alarm 10%, calm 8%) back the denied audit row, the integrity alert and diff lines.

### WCAG AA contrast (WCAG 2.x relative luminance, computed 2026-12-07)

| Text | on Deep `#011d1c` | on Canvas `#012624` | on Raised `#003734` |
|---|---|---|---|
| Heading `#ffffff` | 17.59 | 16.10 | 13.16 |
| Body `#edfffe` | 17.03 | 15.60 | 12.74 |
| Secondary `#bbc7c6` | 10.13 | 9.28 | 7.58 |
| Stat `#fde9ff` | 15.31 | 14.02 | 11.45 |
| Alarm `#ff8f80` | 7.95 | 7.28 | 5.95 |
| Infra `#f2c14e` | 10.48 | 9.60 | 7.84 |
| Unknown `#c5cdda` | 10.99 | 10.06 | 8.22 |
| Calm `#8ee3cf` | 11.76 | 10.77 | 8.80 |
| Focus ring `#cbfffc` (non-text, needs 3:1) | 16.12 | 14.76 | 12.06 |

Composite backgrounds:

| Pair | Ratio |
|---|---|
| Body on the denied audit row (alarm tint over raised, `#1a403c`) | 11.04 |
| Secondary on the denied audit row | 6.57 |
| Alarm on the denied row / integrity alert | 5.15 |
| Alarm diff `-` line on its tint over deep | 6.90 |
| Calm diff `+` line on its tint over deep | 9.86 |
| Secondary on the control row (`#002e2c`) | 8.48 |
| Stat on the control row | 12.81 |
| Secondary on a hovered list row (`#012e2b`) | 8.48 |
| Secondary on the live-update flash (`#0b4c47`) | 5.66 |
| Placeholder `#8fa3a1` on an input (deep) | 6.64 |
| On-light `#011d1c` on the gradient stops `#cbfffc` / `#edfffe` / `#fffdfa` / `#fad1ff` | 16.12 / 17.03 / 17.32 / 13.09 |

Every pair passes AA (4.5:1). The lowest are alarm on raised (5.95) and alarm on the alarm tint
(5.15). Not used: `#707777` as text, and dark text on the teal end of a teal gradient (3.76).

## Typography

- **Family:** `"Inter", ui-sans-serif, system-ui, -apple-system, "Segoe UI", Roboto, sans-serif`. No font file is shipped and no font is requested from outside: Inter is used where it is installed, otherwise the platform UI face.
- **Weights:** 400 and 500 only.
- **Mono:** JetBrains Mono (self-hosted, already in `webui/static/fonts`) only for strings a person would copy or match: commits, run ids, commands, paths, test ids, timestamps.

| Role | Size | Notes |
|---|---|---|
| Verdict word | 40px (32px at 375px) | uppercase, 0.08em, with a 36px glyph |
| Page title (h1) | 28px (20px at 375px) | -0.02em |
| Big numbers | 22–32px | Stat pink, tabular |
| Section label (h2) | 13px | uppercase, 0.12em; the heading itself, never a kicker above one |
| Body | 16px (15px at 375px) | measure ≤ 75ch |
| Tables, notes | 13–14px | |
| Smallest text | 12px | nothing below 12px |

## Layout
- Rail 248px (deep), main column up to 1440px, 48px side padding.
- Section gap 48px (28px at ≤760px); card padding 32px (18px).
- Compact inside tables: line score, run ledger, suspects, audit log, list rows (cells 6–14px).
- **Detail page order:** header (test, repo, commits, status, replay chip) → Answer → Proof → Decision → How Witness got here (only when `triage.json` / `prediction.json` exist) → Receipts (suspects, recipe, audit; suspects full width for a regression) → Runs.
- **List:** filter chips, then "Waiting for a person" rows first, then "Everything else".
- **Quarantines:** "Expired or expiring soon" first, then "Active and drafts"; days to expiry as a big number with the state in words.
- **≤760px:** the rail becomes a wrapped row of page links; the line score becomes totals cards plus one row per axis; every table stacks into cards.

## Elevation & Depth
Depth comes only from the surface stack (deep → canvas → raised) and 1px hairlines. No
box-shadow anywhere. Focus is a 2px `#cbfffc` ring with 2px offset.

## Shapes
Two radii: 16px for cards, 6px for chips, buttons, inputs, marks, command blocks (plus 2px on
the thin budget ticks and suspect bars, which are measurement, not shape). No pills, no
one-sided bars on rounded boxes (use a full border or a tint).

## Components

### Answer
Label "Answer"; verdict chip at 40px (word + glyph, semantic colour, no border); "FINAL ·
decided by the harness under rule N, not by a model"; the rule's sentence; "Action: …"; the
rule's conditions with ✓/✕; the evidence link; a models line. When no model ran, the models
line says so ("No model was used… Axis order from …"); the "Proposed by models" box appears only
when a model call or a model-chosen order is on record. An unknown whose original failure never
recurred reads "No reproduction: the failure did not recur", with the rerun tally, and links to
the saved runs.

### Proof (line score)
Two rows (failing, last good) by the axis columns in run order. Column heads: axis name, what
the axis changes, runs planned. One 28px mark per saved run; a pink dot under a cited one.
Totals Pass / Same / Other in Stat pink; a non-zero Same takes Alarm, a non-zero Other with a
real "failed differently" takes Infra; zeros recede to secondary.

### Decision
Next step, who owns it, the quarantine expiry (with its state in words) at every stage, the
document button (the page's one gradient primary action), and "Approving happens in the CLI".

### How Witness got here
Key/value list from `triage.json` and `prediction.json`: method (+ its semantics), config,
runs (fresh or replayed, and from where), route, infra rule (version, fired or not, reasons,
patterns, corroborating failures), models (skipped, or the guesses and their confidences, and
the call count), axis order and its source, similar past failures, the prediction (verdict chip,
route, reason, evidence count, ranked commits), cost (a `null` value reads "not measured", never
0; a saved 0.0 spend with no model calls reads "0.00 (no model calls)"), notes and errors.

### Chips
`lv lv-<state>`: 12px uppercase 0.12em, 1px border in the state colour, glyph first. Tags
(Synthetic, Replayed from saved runs, evidence) use the same shape without a glyph.

### Buttons
Quiet: canvas fill, hairline border, white uppercase label. Primary: the light gradient with
`#011d1c` text, at most one per page (Read the escalation/proposal, Start, Check, Build the demo,
Open the run).

### Tables
Heads 12px uppercase secondary over a 22% hairline; rows separated by 10% hairlines. Outcome
colour belongs to the glyph only; row text stays body colour.

### Motion
Only the live pulse (opacity) on running investigations, and a short background flash when a
live region updates or a run is opened from a mark. Both stop under `prefers-reduced-motion`.

## Do's and Don'ts

### Do:
- Put the Answer first at every width.
- Pair every state colour with its word and a drawn glyph.
- Use Stat pink only for big compared numbers.
- Keep tables compact and the space between cards generous.
- Say "not measured" for a null cost.

### Don't:
- Don't use shadows, glass, blur or gradients other than the one primary button and the list-header glow.
- Don't set text in `#707777`, or anything under 12px.
- Don't use the semantic colours for decoration, headings or links.
- Don't put a label above a heading; the heading is the label.
- Don't imply a model decided the verdict; models only fill triage fields.
- Don't use the reference's name, logo or wordmark anywhere.
