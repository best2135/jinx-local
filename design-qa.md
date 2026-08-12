# Design QA — Linear reference checkpoint

## Evidence

- Source visual truth: `C:/Users/craft/AppData/Local/Temp/jinx-linear-audit/02-linear-reference.png`
- Supplied system files: `C:/Users/craft/Downloads/DESIGN.md`, `tokens.json`,
  `variables.css`, and `theme.css`
- Desktop dark implementation: `C:/Users/craft/AppData/Local/Temp/jinx-linear-audit/03-settings-linear-dark.png`
- Desktop light implementation: `C:/Users/craft/AppData/Local/Temp/jinx-linear-audit/04-settings-linear-light.png`
- Mobile dark implementation: `C:/Users/craft/AppData/Local/Temp/jinx-linear-audit/06-settings-mobile-dark.png`
- Desktop comparison viewport: 1280 × 720 CSS px at device scale 1
- Tablet validation viewport: 1024 × 768 CSS px at device scale 1
- Mobile comparison viewport: 390 × 844 CSS px at device scale 1
- State: Settings route, backend offline, controls disabled, dark and light themes

The source is a style-reference viewer rather than a Settings mock, so the QA
compares the provided visual system—not identical page content. The source and
desktop implementation were emitted together in the same comparison input.

## Full-view comparison

The implementation now matches the supplied direction at the system level:
the exact midnight canvas and Carbon/Obsidian/Graphite surface ladder, Inter
interface typography, mono technical labels, compact 4px-derived rhythm,
hairline division, low-radius controls, and one electric-periwinkle action language.
Settings is structurally different from the prior centered stack: it uses a
labelled workspace sidebar, a local page index, and a divided two-column
configuration canvas.

## Focused-region comparison

- **Typography:** Settings display and work-view hierarchy were inspected at
  desktop and mobile. Inter/JetBrains Mono are loaded through `next/font`;
  weights are capped through the Tailwind theme at 590.
- **Spacing and layout:** the Settings title/index, section label rail, field
  grid, model rows, and responsive single-column collapse were inspected.
- **Colors:** source and implementation dark captures show the same near-black
  balance, graphite hairlines, white/Mist/Ash text hierarchy, and restrained
  restrained periwinkle use. The separate light mapping remains legible.
- **Images/assets:** this route and the supplied style target do not require
  product imagery. Existing navigation icons remain functional product chrome;
  no replacement raster asset was needed for this checkpoint.
- **Copy:** Jinx-specific labels describe the actual local assistant, model,
  and device workflows; reference-viewer copy was intentionally not copied.

## Comparison history

### Pass 1 — blocked

- **P1 layout:** the offline notice incorrectly occupied the first CSS-grid
  cell and pushed fields into unintended narrow columns.
- **P2 responsive header:** the mobile `Local runtime` label competed with
  route navigation and clipped later routes.
- **P2 tablet density:** the labelled workspace sidebar plus the Settings page
  index cramped the content column at 1024px.

Fixes:

- Explicitly anchored every non-header section child to grid column two while
  keeping the section heading as the left rail; normalized all children back to
  column one at the mobile breakpoint.
- Hid the redundant runtime label below 480px and tightened mobile route links.
- Moved the labelled shell sidebar and page-level Settings index to their
  horizontal responsive forms below 1200px.

### Pass 2 — passed

Post-fix desktop and mobile captures show no overlap, clipped persistent
controls, broken field grid, or unusable navigation. The offline state remains
in reading order and does not suppress the rest of the configuration context.

## Findings

No actionable P0/P1/P2 visual findings remain for the Settings checkpoint.

P3 follow-up: the source relies on Berkeley Mono; JetBrains Mono is the supplied
reference's approved substitute and therefore acceptable. Populated, active
download, pairing-QR, dirty-save, and successful-save states still require
visual smoke testing when the local FastAPI service is available.

### Accent revision

At user direction, the source lime accent was replaced after the original pass
with a cool electric periwinkle: `#9ca7ff` in dark mode and contrast-safe
`#5261c8` in light mode. Dark and light Settings captures were rechecked after
the token change. The accent remains confined to focus, active indicators, and
primary actions; layout and semantic status colors are unchanged.

## Primary interactions tested

- Route and settings-section navigation remained present at desktop/mobile.
- Theme toggle was exercised in both directions.
- Disabled/offline field and action states were inspected.
- Desktop-to-mobile reflow was inspected at 1280px, 1024px, and 390px.

No new application console error was observed; the expected backend-offline
notice was present because FastAPI was not running during capture.

## Landing redesign checkpoint

### Evidence

- Before: `C:/Users/craft/AppData/Local/Temp/jinx-centered-landing/00-before.png`
- Desktop dark: `C:/Users/craft/AppData/Local/Temp/jinx-centered-landing/01-centered-desktop-dark.png`
- Mobile dark: `C:/Users/craft/AppData/Local/Temp/jinx-centered-landing/02-centered-mobile-dark.png`
- Mobile light: `C:/Users/craft/AppData/Local/Temp/jinx-centered-landing/03-centered-mobile-light.png`
- Desktop comparison viewport: 1280 x 720 CSS px
- Mobile comparison viewport: 390 x 844 CSS px

The before and after desktop captures were emitted together in the same visual
comparison input. The old route mixed public orientation with workspace chrome,
a split hero, numbered capability rows, and a fake dashboard preview. The new
route uses an independent landing header and a centered, single-focus product
introduction. The workspace sidebar remains available after entering Chat.

### Comparison history

#### Pass 1 - blocked

- **P1 build:** a stray closing brace in `motion.css` prevented the development
  bundle from compiling after the landing animation selector changed.

Fix:

- Removed the unmatched brace and restarted the development bundle from a clean
  `.next/dev` cache. Production build and the fresh development route compile.

#### Pass 2 - passed

- Desktop dark fills 1280 x 720 without horizontal or vertical overflow.
- Mobile dark and light fill 390 x 844 without horizontal overflow.
- `/` contains the landing header and no `.app-rail`; `/chat` restores the
  workspace navigation and conversation drawer behavior.
- Theme switching persists and updates the full landing token mapping.
- A fresh browser tab reports no application console errors.
- The centered content order remains logical: brand, headline, explanation,
  primary/secondary entry actions, workspace links, privacy statement.

### Findings

No actionable P0/P1/P2 visual findings remain for the centered landing
checkpoint. The small circular `N` visible at the lower-left of browser captures
belongs to the Codex browser annotation overlay, not the application DOM.

## Final result

final result: passed
