# Design — Jinx AI

A locked design system for this app, produced by a Hallmark `redesign` run (see
`.claude/skills/hallmark`). Every page redesign reads this file before emitting code.
Do not regenerate per page — extend or amend this file when the system needs to grow.

## Changelog

- **2026-08-03 — mobile nav explicitly dropped, not deferred.** A working
  `HeaderNav.tsx` hamburger + dropdown for `< 640px` was built and verified,
  then reverted at the user's request once a separate native `jinx-mobile`
  app (Expo/React Native) entered scope — see AGENTS.md's "Mobile companion
  app" section and `MOBILE_APP_SPEC.md`. Phones get the dedicated app, not a
  squeezed desktop nav; `HeaderNav.tsx` staying `hidden sm:flex` with zero
  mobile fallback is intentional, don't reintroduce a mobile menu here
  without asking first.
- **2026-08-01 — dark mode: manual toggle + true black.** Follow-up to the
  entry below: the auto-only (`prefers-color-scheme`) dark mode "looked
  hideous" and the user wanted (a) a visible way to switch themes, not just
  OS-following, and (b) true solid black, not the warm-tinted near-black
  `color.md`'s dark-mode recipe produces (that recipe's "never pure black"
  rule is a default, not a rule that survives an explicit user ask — this is
  the documented override). Added: `ThemeToggle.tsx` (sun/moon icon button
  in the header, persists to `localStorage`, sets `data-theme` on `<html>`),
  an inline blocking script in `layout.tsx`'s `<head>` per Next's own
  ["preventing flash before hydration"](node_modules/next/dist/docs/01-app/02-guides/preventing-flash-before-hydration.md)
  guide so the stored choice applies before first paint, and
  `:root[data-theme="dark"]` / `:root[data-theme="light"]` token blocks in
  `globals.css` that override the `@media` block either direction. Dark
  paper is now `oklch(0% 0 0)` — literal black. Card/border separation
  (`--color-paper-2`, `--color-rule`) leans on a visible *step* rather than
  a WCAG contrast-ratio target, since that formula compresses hard near
  L=0 and undersells how visible e.g. `#000` vs `#171717` actually reads —
  text-bearing tokens are still properly contrast-verified.
- **2026-08-01 — nav polish, hero visual, dark mode restored.** User feedback:
  nav "feels cheap," hero had dead space on the right, wanted dark mode back.
  Fixes, all within Coral (no theme change this time): (1) nav — thicker
  Logomark stroke, bigger wordmark, `HeaderNav.tsx` client component adds a
  real active-page state (filled pill, `aria-current="page"`), `.btn`/`.card`
  got a barely-there box-shadow for elevation instead of pure flat fills; (2)
  hero — a `ChatPreview` component (real message-bubble styling reused from
  `ChatClient`, not a generic illustration or stock photo — Hallmark bans
  hand-rolled decorative SVG/AI-illustration-look graphics) fills the
  right column, slightly rotated, showing actual product voice as the
  "creative" element instead of invented artwork; (3) dark mode — full
  `@media (prefers-color-scheme: dark)` token set in `globals.css` built
  from `color.md`'s dark-mode recipe (paper 12–18% L, ink 92–96% L, accent
  lightness up / chroma down, same anchor hue 35 — never a naive `100% - L`
  invert), contrast-verified via the same OKLCH→sRGB script used throughout
  this project. No manual toggle — follows OS `prefers-color-scheme`, same
  as the very first (pre-Hallmark) version of this app.
- **2026-08-01 — switched theme from Hum to Coral, genre from playful to
  modern-minimal.** The Hum pass (vibrant pear-yellow, multi-accent, marquee footer,
  pulsing character mark) was live-reviewed by the user and rejected outright — "looks
  so bad," specifically calling out the marquee motion and the yellow accent. Per
  Hallmark's own guidance ("if a page genuinely needs something design.md doesn't
  allow, amend design.md first, not override locally"), this is a system-level
  amendment, not a one-page override. Hum's signature moves (character-mark pulse,
  star-burst, color-shift tinted cards, marquee footer) are gone entirely — Coral
  doesn't use any of them.

## Genre
modern-minimal

## Macrostructure family

- **Marketing pages** (`/`): quiet typographic hero, left-aligned, no illustration or
  character mark — "the hero doesn't need depth, it needs a strong typographic
  anchor." Below fold: two neutral bordered cards (no colour tinting).
- **App pages** (`/chat`, `/image`): Workbench-flavored — function carries the page,
  no enrichment. Same neutral card/button system as marketing pages.
- **Content pages**: none currently.

## Theme — Coral

Warm-grey paper, single restrained coral accent used only as a highlighter (focus
rings, links, error text) — never as a fill. Primary CTAs are ink-filled, not
accent-filled.

- `--color-paper`    oklch(96% 0.008 35)
- `--color-paper-2`  oklch(93% 0.010 35)
- `--color-ink`      oklch(20% 0.010 35)
- `--color-ink-2` (muted text) oklch(42% 0.010 35) — 7.5:1 vs paper
- `--color-accent` (coral, surfaces/tints only) oklch(62% 0.16 32)
- `--color-accent-ink` (coral, text/icon/focus)  oklch(50% 0.16 32) — 5.77:1 vs paper
- `--color-rule`     oklch(88% 0.008 35)
- `--color-focus`    oklch(50% 0.16 32)

Accent occupies ≤3% of any viewport — highlighter, not a colour block. Zero-chroma
neutrals and pure-white-adjacent paper are permitted in this genre (gate loosened for
modern-minimal), but paper still carries a trace of warm chroma, never `#fff`.

**Dark mode** via `prefers-color-scheme`, same anchor hue (35), built from
`color.md`'s dark-mode recipe — see the changelog entry above.

## Typography

- Display / body: **Geist Sans**, via `next/font/google`. Single-family discipline
  (modern-minimal genre rule — display and body share one family).
- Labels / mono: **Geist Mono**.
- No serif anywhere. Headings roman, never italic.

## Spacing

Unchanged from the Hum pass — 4-point scale, same token names.

## Radius

`--radius-card` 12px · `--radius-pill` 999px (buttons only) · `--radius-input` 8px.
Smaller/tighter than Hum's — modern-minimal restraint, not Hum's big-rounded warmth.

## Motion

Minimal. Reveals are off. Route-change fade only (`--ease-out`, 120–180ms). No
character pulse, no star-burst, no marquee, no bounce/spring easings anywhere — all
Hum-specific and now removed.

## Microinteractions stance

Composed, not celebratory. Silent success everywhere, including the "reply arrived" /
"image generated" moments — no micro-celebration animation on either.

## CTA voice

- **Primary** — `.btn`: solid ink fill, paper-colored text, pill radius, subtle
  opacity-on-hover. "Black-filled primary" per modern-minimal's canonical pair.
- **Secondary** — `.btn--outline`: hairline border, transparent fill, ink text.
- No accent-filled buttons anywhere.

## Per-page allowances

- Marketing (`/`) — typography-only hero, no enrichment.
- App pages (`/chat`, `/image`) — same restraint; function carries the page.

## What pages MUST share

- The `Logomark` glyph (ink-on-paper-2 badge, no colour, no animation).
- The single coral accent and its highlighter-only deployment.
- Geist Sans + Geist Mono.
- The `.btn` / `.btn--outline` system.
- N1a nav (wordmark, 5 links: chat/image gen/video gen/archive/settings,
  theme toggle — no sign-in, that was removed with Discord OAuth). Desktop
  only, no mobile fallback — phone users get the native `jinx-mobile` app
  instead, see the changelog entry below and AGENTS.md's "Mobile companion
  app" section.
- Ft2 quiet single-line footer.
- One deadpan copy aside per page, kept from the Hum pass — still the voice
  reconciliation with Jinx's actual Discord persona.

## What pages MAY differ on

- Section rhythm/composition within the page-type family.

## Exports

Not emitted this pass — token values live directly in `src/app/globals.css`.
