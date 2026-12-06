---
name: Witness
description: The investigation is scored like a game; the line score decides before the prose explains.
colors:
  scoreboard-green: "#123c2f"
  scoreboard-green-raised: "#1c4b3c"
  scoreboard-rule: "#2b5a4a"
  rail-ink: "#dfe9e4"
  rail-dim: "#a9c0b6"
  hot-cream: "#ffd9cf"
  ground: "#eef1ef"
  board-white: "#fbfcfb"
  control-tint: "#f3f6f4"
  ink: "#14201b"
  ink-2: "#4a5852"
  ink-3: "#59665f"
  rule: "#d3dbd7"
  rule-2: "#e5eae7"
  same-vermilion: "#c93d23"
  same-tint: "#fbebe7"
  diff-amber: "#875c00"
  diff-tint: "#fbf3e2"
  not-run-sage: "#5d6a64"
  zero-total: "#7a8680"
  unknown-slate: "#33557a"
  unknown-tint: "#e7eef6"
  focus-blue: "#1f5f9e"
  target-highlight: "#fff6dc"
typography:
  display:
    fontFamily: "Barlow Condensed, Arial Narrow, sans-serif"
    fontSize: "66px"
    fontWeight: 700
    lineHeight: 0.9
    letterSpacing: "0.005em"
  headline:
    fontFamily: "Barlow Condensed, Arial Narrow, sans-serif"
    fontSize: "36px"
    fontWeight: 700
    lineHeight: 1.05
    letterSpacing: "0.005em"
  numeral:
    fontFamily: "Barlow Condensed, Arial Narrow, sans-serif"
    fontSize: "36px"
    fontWeight: 700
    lineHeight: 1
    fontFeature: "tnum"
  title:
    fontFamily: "Barlow Condensed, Arial Narrow, sans-serif"
    fontSize: "22px"
    fontWeight: 700
    lineHeight: 1
    letterSpacing: "0.02em"
  section:
    fontFamily: "Public Sans, system-ui, sans-serif"
    fontSize: "15px"
    fontWeight: 600
    lineHeight: 1.3
  body:
    fontFamily: "Public Sans, system-ui, sans-serif"
    fontSize: "14px"
    fontWeight: 400
    lineHeight: 1.5
    fontFeature: "tnum"
  label:
    fontFamily: "Barlow Condensed, Arial Narrow, sans-serif"
    fontSize: "14px"
    fontWeight: 700
    lineHeight: 1.05
    letterSpacing: "0.08em"
  mono:
    fontFamily: "JetBrains Mono, ui-monospace, Consolas, monospace"
    fontSize: "12.5px"
    fontWeight: 400
    lineHeight: 1.6
rounded:
  hairline: "1px"
  tag: "2px"
  control: "3px"
  panel: "4px"
spacing:
  xs: "6px"
  sm: "10px"
  md: "14px"
  panel-gap: "20px"
  panel-pad: "22px"
  page-x: "30px"
components:
  panel:
    backgroundColor: "{colors.board-white}"
    rounded: "{rounded.panel}"
    padding: "18px 20px"
  verdict-block:
    backgroundColor: "{colors.scoreboard-green}"
    textColor: "{colors.rail-ink}"
    rounded: "{rounded.panel}"
    padding: "20px 22px"
  rail-link:
    textColor: "{colors.rail-ink}"
    padding: "9px 22px"
  rail-link-active:
    backgroundColor: "{colors.scoreboard-green-raised}"
    textColor: "#ffffff"
    padding: "9px 22px"
  button-on-green:
    backgroundColor: "#ffffff"
    textColor: "{colors.scoreboard-green}"
    rounded: "{rounded.control}"
    padding: "8px 14px"
  button-on-green-hover:
    backgroundColor: "{colors.hot-cream}"
  button-copy:
    backgroundColor: "#26342e"
    textColor: "#e3ece7"
    rounded: "{rounded.control}"
    padding: "4px 9px"
  command-block:
    backgroundColor: "{colors.ink}"
    textColor: "#e3ece7"
    typography: "{typography.mono}"
    rounded: "{rounded.control}"
    padding: "12px 14px"
  evidence-tag:
    textColor: "{colors.ink-2}"
    rounded: "{rounded.tag}"
    padding: "0 6px"
  synthetic-tag:
    backgroundColor: "{colors.same-tint}"
    textColor: "#9b2c17"
    rounded: "{rounded.control}"
    padding: "0 8px"
  score-mark:
    rounded: "{rounded.control}"
    size: "26px"
  total-cell:
    backgroundColor: "{colors.control-tint}"
    textColor: "{colors.ink}"
    typography: "{typography.numeral}"
---

# Design System: Witness

## Overview

**Creative North Star: "The Line Score"**

Witness scores an investigation the way a scorer keeps a ballgame: a two-row line score (the failing commit against the last good commit) across axis columns, one drawn mark per rerun, totals in big condensed numerals at the right. The comparison that decides the verdict is legible before a single sentence is read. A deep scoreboard-green rail and verdict block frame a cool white board on a pale green-grey ground; everything else is hairline rules, ink, and three state colours that only ever mean a run outcome.

The system is dense and documentary rather than decorative. Condensed caps carry numerals, column heads and the verdict word; a plain humanist sans carries every sentence; monospace appears only where a person would copy or match a string (commits, IDs, commands, file paths, timestamps). Depth comes from tone (green against white against ground), never from shadow. Motion exists only to say something is still live.

**Key Characteristics:**
- Two-row line score with drawn SVG marks and condensed totals as the page's lead object.
- Scoreboard green reserved for the shell rail and the verdict block; the board itself is white.
- Three state hues (vermilion, amber, slate) carry run outcomes and nothing else.
- Hairline rules, a 2px ink rule under every table head, 4px panel corners.
- No shadows, no gradients, no entrance animation; one live pulse.

## Colors

A cool, nearly monochrome green-grey field where colour is spent only on outcomes and on the two green scoreboard surfaces.

### Primary
- **Scoreboard Green** (`scoreboard-green`): the left rail and the verdict block, and nothing else at large scale. Also the text colour of white buttons placed on green, the `::selection` background, and the "chain intact" status.
- **Raised Scoreboard Green** (`scoreboard-green-raised`): hover and active row in the rail.
- **Scoreboard Rule** (`scoreboard-rule`): hairlines between verdict conditions and above the decision-owner block.
- **Rail Ink / Rail Dim** (`rail-ink`, `rail-dim`): primary and secondary text on green. Rail Dim also stands in for the verdict word while no verdict exists.
- **Hot Cream** (`hot-cream`): the verdict word and rail status for regression and flake, the hover of white-on-green buttons, and the focus ring on green surfaces.

### Secondary (state colours: run outcomes only)
- **Same-Way Vermilion** (`same-vermilion`): failed the same way. Marks, non-zero SAME totals, ledger rows, the top suspect score, human actors in the audit log, broken-chain status, and the live pulse. Adapted from the contract's #d4442a to hold text contrast on white.
- **Different-Way Amber** (`diff-amber`): failed differently. Marks, non-zero OTHER totals, warnings, "chain still open". Adapted from the contract's #c48a10 (then #a8740a) to #875c00 so text meets 4.5:1 on every surface.
- **Unknown Slate** (`unknown-slate`): error, timeout and skipped runs, and agent actors in the audit log. A pale variant (#cfe0f2) is the verdict word for UNKNOWN on green.
- **Tints** (`same-tint`, `diff-tint`, `unknown-tint`): pale grounds paired with their state; `same-tint` backs the Synthetic tag.

### Neutral
- **Ground** (`ground`): page background behind panels.
- **Board White** (`board-white`): every panel: the line score board, lower-row columns, the run ledger.
- **Control Tint** (`control-tint`): the last-good (control) row, the totals column and its head, and inline output blocks. It marks "the reference" without a new hue.
- **Ink, Ink 2, Ink 3** (`ink`, `ink-2`, `ink-3`): primary text and pass marks; secondary text, column heads, legends; tertiary captions, axis plans, roles, timestamps. Ink is also the command-block background.
- **Not-Run Sage** (`not-run-sage`): the "not run" text in empty line-score cells.
- **Zero Total** (`zero-total`): a total of zero, so zeros recede and non-zero totals carry the read.
- **Rule / Rule 2** (`rule`, `rule-2`): panel borders and the totals divider; cell and row hairlines, empty budget ticks.
- **Focus Blue** (`focus-blue`): the 2px focus ring on light surfaces.
- **Target Highlight** (`target-highlight`): a ledger row reached by a mark link, and the fade-from colour of live-swapped regions (flash starts at #ffe6a6).

### Named Rules
**The Outcome-Only Colour Rule.** Vermilion, amber and slate mean a run outcome (or the actor and chain status that derive from it). They never decorate a heading, a button or a panel.

**The Two Green Surfaces Rule.** Scoreboard green fills the rail and the verdict block. A third green surface would dilute the verdict.

**The Receding Zero Rule.** Zero totals drop to `zero-total`; only a non-zero SAME or OTHER total takes its state colour.

## Typography

**Display Font:** Barlow Condensed 400/700 (self-hosted; fallback Arial Narrow)
**Body Font:** Public Sans variable (self-hosted; fallback system-ui)
**Label/Mono Font:** JetBrains Mono variable (self-hosted; fallback ui-monospace, Consolas)

**Character:** Condensed scoreboard caps against a sober civic sans: the numbers shout, the sentences explain. Tabular numerals are on for the whole body.

### Hierarchy
- **Display** (700, 66px, 0.9, uppercase): the verdict word only. 54px under 760px; 46px in Rail Dim while pending.
- **Headline** (700, 36px, 1.05): the test ID in the page header; 28px under 760px. Mono strings inside it inherit the condensed face.
- **Numeral** (700, 36px, 1): line-score totals. Smaller condensed numerals follow the same voice: 28px phone totals, 22px row names, 18–20px budget counts and suspect scores, 16px condition values.
- **Section** (Public Sans 600, 15px, 1.3): panel headings, with a 13px Ink 2 aside on the same baseline.
- **Body** (Public Sans 400, 14px, 1.5): all prose; 13–13.5px in dense panels, 12–12.5px for notes and captions.
- **Label** (Barlow Condensed 700, 13–16px, 0.06–0.12em, uppercase): column heads, ledger heads, rail section head and status words, recipe step numbers, audit actors, the FINAL signoff, the evidence tag.
- **Mono** (JetBrains Mono, 11.5–12.5px): commits, IDs, commands, file names, timestamps; never prose.

### Named Rules
**The Numbers-In-Condensed Rule.** Any count or score a person compares is set in Barlow Condensed 700; prose never is.

**The Copyable-Only Mono Rule.** Monospace marks a string a person would copy or match against a terminal. Labels and sentences stay in Public Sans.

## Layout

A fixed 232px rail plus a fluid main column (padding 24px 30px 40px, 20px vertical gap). The hero row pairs the line-score board (fluid) with a 364px verdict block, stretched to equal height; the board's budget strip pins to its bottom. Below, three columns (suspects, recipe, audit at 1 : 1.25 : 1) with 20px gutters, then the full-width run ledger.

Panels pad 18–22px. Lists run on 6–9px row padding separated by hairlines, so density comes from rules rather than boxes. Line-score body cells pad 28px vertically so marks sit in a generous field.

Responsive: at 1180px the hero stacks and the recipe takes the full lower row above suspects and audit. At 760px the rail becomes a horizontal strip with a scrolling list, the verdict block moves above the board, the line-score table is replaced by a phone layout (two totals cards plus a row-per-axis table), and every grid collapses to one column.

## Elevation & Depth

Flat. Depth is tonal only: scoreboard green over board white over ground, with 1px `rule` borders defining panels. There is no box-shadow anywhere except the expanding ring of the live pulse, which is motion, not elevation.

### Named Rules
**The Tone-Not-Shadow Rule.** A surface is separated by a tone step or a hairline, never a drop shadow.

## Shapes

Near-square. Panels and the verdict block take 4px corners; marks, buttons, command blocks and the Synthetic tag 3px; the evidence tag and focus ring 2px; budget ticks 1px. Circles are reserved for meaning: the pass mark, the evidence dot under a mark, the status dot and the pulse. Table heads close with a 2px ink rule; every other divider is a 1px hairline. The one dashed border boxes the "proposed by models" note on green (#4d7768), setting model output apart from the harness's decision.

Marks are drawn SVG symbols on a 20-unit grid at stroke 2.6: filled circle (passed), X (failed the same way, and in Ink 2 for unclear), triangle (failed differently), and bar glyphs for error, timeout and skipped. Shape and colour both encode the outcome.

## Components

### Line Score (signature)
- **Structure:** fixed-layout table; 118px row-name column, one column per axis, three 50px totals columns (PASS, SAME, OTHER) on Control Tint behind a `rule` divider.
- **Heads:** Label-style axis name with a 11.5px Ink 3 "n planned" line, bottom-aligned in a 64px head, closed by a 2px ink rule.
- **Rows:** "Failing" and "Last good" in 22px condensed with a role caption and mono commit; the control row sits on Control Tint.
- **Marks:** 26px square cells in a three-across grid; 22px SVG glyph in its state colour; Rule 2 background on hover; a 4px dot at the foot marks a run cited as evidence. Each mark links to its ledger row.
- **Empty cells:** "not run" in Not-Run Sage, or a dash on the control row.
- **Below:** legend (14px glyphs, 12.5px Ink 2), the stop sentence, and budget ticks (12px bars, used in Ink, unused in Rule 2) with condensed counts.

### Verdict Block (signature)
- **Surface:** Scoreboard Green, 4px corners, 20px 22px padding, 12px internal gap.
- **Content order:** verdict word (Display, white; Hot Cream for regression and flake; pale slate for unknown), signoff line with a condensed FINAL, rule summary, conditions list with check / cross icons (#9fdcc2 met, #f6a998 unmet) and condensed values, evidence link, dashed models note, then the decision-owner block pinned to the bottom.
- **Pending:** the word drops to 46px Rail Dim and the signoff carries the live pulse.

### Buttons
- **On green:** white fill, Scoreboard Green text, 600 weight, 3px corners, 8px 14px, leading 16px icon; hover to Hot Cream over 0.2s.
- **Copy:** dark (#26342e) chip with a #3a4a43 border pinned top-right inside a command block, 600 12px, hover #33453d; label flips to "Copied" for 2.2s.

### Chips
- **Synthetic tag:** Same Tint ground, #e0a596 border, #9b2c17 text, 600 12px, 3px corners.
- **Evidence tag:** outlined in `rule`, condensed 12px caps in Ink 2, 2px corners.

### Cards / Containers
- **Corner Style:** 4px.
- **Background:** Board White on Ground.
- **Shadow Strategy:** none (see Elevation & Depth).
- **Border:** 1px `rule`.
- **Internal Padding:** 18px 20px; the hero board 20px 22px 18px.

### Navigation
- **Rail:** sticky full-height green column; WITNESS wordmark in 27px condensed caps; a condensed caps section head with a count; links in 13.5px with a mono test name and a condensed status word (Hot Cream for regression and flake). Hover and active take Raised Scoreboard Green; active goes white at 600. The synthetic-data note sits at the rail foot.
- **Mobile:** the rail becomes a horizontal strip; the list scrolls sideways with 3px-cornered pills.

### Tables and Lists
- **Run ledger:** 13px rows on 1px Rule 2 hairlines under a condensed caps head with a 2px ink rule; each row takes its outcome colour; numerals right-aligned; raw output in a collapsible Control Tint block. A linked row lands on Target Highlight with a 1.6s flash.
- **Suspects, recipe steps, audit:** hairline-separated rows with a condensed leading number or actor. Recipe steps are disclosures with a drawn chevron that rotates 90° over 0.2s.

### Status and Motion
- **Live pulse:** a 9px vermilion dot with an expanding ring, 1.6s, `cubic-bezier(.16,1,.3,1)`, shown only while an investigation is running.
- **Live swap:** a region replaced by polling fades from Target Highlight over 0.6s.
- **Reduced motion:** pulse and swap are switched off.

## Do's and Don'ts

### Do:
- **Do** make the line score the first thing read: marks and condensed totals before any verdict prose.
- **Do** encode every run outcome with both a drawn glyph and its state colour, so the score survives without colour.
- **Do** keep zero totals in Zero Total and let only non-zero SAME or OTHER totals take vermilion or amber.
- **Do** use the 2px Focus Blue ring on light surfaces and the Hot Cream ring on the rail and verdict block.
- **Do** set every compared number in Barlow Condensed 700 and every sentence in Public Sans.
- **Do** separate surfaces with tone and 1px hairlines; close table heads with a 2px ink rule.

### Don't:
- **Don't** reduce the verdict to a coloured pill on a run table; the verdict lives in the green block beside the score.
- **Don't** animate evidence marks in; there is deliberately no entrance animation, and evidence never waits on one.
- **Don't** use vermilion, amber or slate for decoration, headings or calls to action.
- **Don't** add drop shadows, gradients or a third green surface.
- **Don't** set prose, labels or headings in monospace.
