# Design — Jinx AI

A locked design system for this app, produced by a Hallmark `redesign` run (see
`.claude/skills/hallmark`). Every page redesign reads this file before emitting code.
Do not regenerate per page — extend or amend this file when the system needs to grow.

## Changelog

- **2026-08-08 - local workstation redesign.** The user requested a complete
  product-wide revamp based on local-AI workspaces (Open WebUI/LM Studio),
  ComfyUI's queue/history language, and Runway's media-studio flow. The active
  system is now a graphite workbench with paper mode, warm action amber, cool
  runtime signals, crisp dividers, square-edged controls, and one coherent
  visual vocabulary across chat, generation, archive, and settings. Business
  logic, routes, model persistence, and local-only guarantees are unchanged.

- **2026-08-07 - roleplay scene images.** Chat can now keep an optional local
  image model beside the conversation model. The control stays inside the
  existing quiet composer language: a small `visuals` toggle reveals the same
  installed-model picker used by the generation workbenches, and rendered
  scenes appear as restrained inline attachments rather than a separate feed.
- **2026-08-07 - monochrome fallback.** The user asked to return to the
  original black-and-white Jinx surface. The active palette is now the
  original near-black/white system with a restrained coral highlight for
  focus and active-route states only. Studio gradients, colored signals,
  ambient effects, and accent-filled primary buttons are disabled; the
  newer model and character-workspace functionality remains unchanged.

## Historical visual contract — monochrome Coral (superseded 2026-08-08)

Jinx is back to its original quiet near-black/white foundation. Light mode is
warm grey paper; dark mode is true black. Coral is the only chromatic note and
is reserved for focus, errors, links, and active-route states. It does not
fill primary buttons or tint whole surfaces. Purple/blue gradients, colored
status accents, ambient glows, and decorative motion are disabled.

The final monochrome override at the end of `src/app/globals.css` is the active
source of truth. The Studio selectors remain as structural hooks for current
routes, but their expressive visual treatment is intentionally neutralized.

- **2026-08-07 - Jinx Studio visual direction.** The user explicitly moved
  the product beyond the black-and-white Coral restraint. The shared shell now
  uses deep ink surfaces, warm paper mode, oxide-red energy, acid-lime and
  mint system signals, restrained texture, and transform/opacity motion. The
  palette is expressive but still local, readable, keyboard-accessible, and
  reduced-motion safe. This supersedes the old accent-never-fills rule; it
  does not revive the rejected Hum marquee, star-burst, character wobble, or
  bounce moves.
- **2026-08-07 - editorial correction.** The first Studio styling pass read
  too much like a generated AI dashboard: purple-blue gradients, soft glow
  shadows, and rounded glass surfaces everywhere. The correction removes that
  visual vocabulary. Jinx now uses an oxide-red and acid-lime signal pair,
  paper/ink blocks, offset print-like shadows, a serif-led homepage hero, and
  only small transform/opacity motion. The system should feel authored and
  slightly tactile, not "AI product" by default.

- **2026-08-07 — chat became a character workspace.** The local chat now has
  an authored assistant identity, a compact context drawer for persona,
  pinned memory, and lorebook notes, plus per-message branching. These are
  intentionally private, machine-local primitives rather than a social feed
  or a character marketplace; the Coral tokens remain the visual foundation,
  while the chat surface is allowed a quieter halo and stronger editorial
  voice so Jinx feels like a place, not a template.
- **2026-08-06 — generation model controls aligned with chat.** Image and
  video now use the same compact pill trigger and searchable installed-model
  popover as chat. The shared primitive keeps focus, hover, empty, error, and
  loading states consistent while the existing per-kind local-storage choice
  remains unchanged.
- **2026-08-06 — generation picker placement.** Image and video popovers open
  below their triggers so the prompt form reads top-to-bottom; chat keeps its
  upward-opening menu above the composer.
- **2026-08-06 — workbench typography tightened.** Functional section headings
  now use sentence case, a slightly firmer display scale, and restrained
  tracking. Conversational copy remains lowercase where it is intentionally
  part of Jinx's voice.
- **2026-08-06 — model picker surfaces unified.** An open selector now reads
  as one joined control: the trigger and its menu share an edge and border
  instead of floating as two separate pills.
- **2026-08-06 — workbench headers removed.** Chat, image, video, archive,
  and settings no longer spend their first viewport on a shared explanatory
  title/description/deadpan block. Functional headings stay inside each
  workbench where they label a real control or section, keeping the primary
  task visible sooner.
- **2026-08-06 — chat composer visual refinement.** The per-conversation
  model control is now a compact monochrome pill with a searchable popover of
  installed models, matching the quiet single-surface composer reference.
  Settings remains the only place to discover or download models; the picker
  stays focused on choosing what is already available for this conversation.
- **2026-08-06 — chat model selection moved into each conversation.** The
  Chat composer now carries a compact installed-only model control containing
  only Ollama models already installed on this machine. Its value is
  persisted with the active chat session, so changing one conversation does
  not silently change
  another. Settings remains the model-management surface and its chat model
  field is now the default for new chats and legacy sessions that have not yet
  pinned a model.
- **2026-08-06 — generation model selection simplified.** Image and video
  workbenches now use one compact installed-only model picker containing only
  models that are installed on this machine. Model discovery, downloads,
  licensing, and storage details remain in Settings; generation pages link there without
  mixing unavailable models into the frequent selection workflow. The last
  valid image and video choices are remembered independently in versioned
  local storage and fall back safely if a model is later removed.
- **2026-08-06 — shell and hierarchy audit.** Re-derived the desktop header as
  a left-clustered product navigation instead of a centered pill-style nav:
  wordmark, then all five product routes (`/chat`, `/image`, `/video`,
  `/archive`, `/settings`), with a restrained coral rule marking the active
  route and the 44px theme control held at the far edge. The deliberate
  desktop-only nav decision below is unchanged. The homepage keeps its
  typographic hero and functional chat preview, while the equal three-card
  capability triptych is now an asymmetric editorial index of linked rows.
  App routes keep functional headings inside their workbenches. Also documented
  the existing Inter exception: only assistant reply prose may use `--font-reply`;
  the rest of the product remains Geist.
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

## Current visual contract - local workbench

The active system treats the website as a private creative workstation rather
than a marketing shell. Dark mode uses graphite surfaces and pale instrument
text; light mode uses warm paper. A single warm amber action colour marks
generation and focus, while cool runtime signals communicate local status.
There are no purple-blue AI gradients, glass cards, decorative glows, or
celebration animations.

Surfaces are layered with thin rules and shallow print-like offsets. Cards are
reserved for real work areas: conversation, prompt controls, render stages,
archive items, and settings sections. Controls use compact corners; large
pills are limited to selectors and status tags. Motion is transform and
opacity only, with reduced-motion fallbacks.

`src/app/globals.css` is the active source of truth. The visual language is
informed by Open WebUI, LM Studio, ComfyUI, and Runway, but the implementation
remains native to this app and does not copy their branding or layouts.

## Genre
local-workbench

## Macrostructure family

- **Marketing pages** (`/`): quiet left-aligned typographic hero paired with a
  functional chat preview, not decorative illustration. Below the fold, an
  asymmetric capability index uses linked editorial rows rather than an equal
  card triptych.
- **App pages** (`/chat`, `/image`, `/video`, `/archive`, `/settings`):
  Workbench-flavored — function carries the page, no explanatory header
  enrichment. Each route starts with its working area and uses the neutral
  card/button/field systems consistently.
- **Content pages**: none currently.

## Retired theme reference - Jinx Studio

Deep ink is the default room; warm paper is the light-mode counterpoint. Oxide
red is the primary energy signal, acid lime marks selection and healthy/local
status, and muted mint stays secondary. Accents can fill a control or a small
surface when they communicate hierarchy; they are never used as a full-page
wash. Avoid purple-blue AI gradients. Keep the palette coherent and tactile.

- `--color-paper`    oklch(96% 0.018 72)
- `--color-paper-2`  oklch(91.5% 0.024 72)
- `--color-ink`      oklch(20% 0.025 35)
- `--color-ink-2` (muted text) oklch(42% 0.010 35) — 7.5:1 vs paper
- `--color-accent` (coral, surfaces/tints only) oklch(62% 0.16 32)
- `--color-accent-ink` (coral, text/icon/focus)  oklch(50% 0.16 32) — 5.77:1 vs paper
- `--color-rule`     oklch(82% 0.025 72)
- `--color-focus`    oklch(50% 0.16 32)

The values above are the original Coral reference. The active editorial
override in `src/app/globals.css` is the source of truth for the current pass:
oxide red `oklch(63% 0.18 29)`, acid lime `oklch(74% 0.16 116)`, warm paper
`oklch(96% 0.018 72)`, and near-black red-brown dark mode.

Accent occupies a small visual budget outside the homepage hero and active
generation states. Zero-chroma neutrals and pure-white-adjacent paper are not
required; the paper token carries a warm chroma and dark mode carries a barely
blue ink tint.

**Dark mode** starts from `prefers-color-scheme` and can be overridden by the
persistent header toggle. Dark paper is a near-black red-brown room so oxide
red remains visible without a synthetic blue glow.

## Typography

- Display / body: **Geist Sans**, via `next/font/google`. Single-family discipline
  (modern-minimal genre rule — display and body share one family).
- Labels / mono: **Geist Mono**.
- Assistant reply prose only: **Inter**, via the `--font-reply` token. This is
  an explicit, narrow product exception; controls, user messages, headings,
  labels, navigation, and every other surface stay on Geist.
- The homepage hero may use a high-contrast editorial serif; app headings stay
  roman Geist for utility and scanning.

## Spacing

Unchanged from the Hum pass — 4-point scale, same token names.
Interactive controls use a 44px minimum target (`--control-min-size`) even
when their visual treatment is compact.

## Radius

`--radius-card` 12px · `--radius-pill` 999px (buttons only) · `--radius-input` 8px.
Smaller/tighter than Hum's — modern-minimal restraint, not Hum's big-rounded warmth.

## Motion

Motion is quiet but present: route fade, gentle rise-in, ambient drift, menu
opening, hover lift, and status pulse. Animate only transform and opacity with
the shared cubic-bezier tokens. `prefers-reduced-motion` collapses these to
near-zero duration. No character wobble, star-burst, marquee, or celebratory
bounce.

## Microinteractions stance

Composed, not celebratory. Silent success everywhere, including the "reply arrived" /
"image generated" moments — no micro-celebration animation on either.

## CTA voice

- **Primary** - `.btn`: ink block with an offset print-like hover shadow.
- **Energy** - `.btn--accent`: oxide-red fill for the main creative action on
  image/video/home, used once per task surface.
- **Secondary** - `.btn--outline`: unfilled rule with a tactile offset hover.

## Per-page allowances

- Marketing (`/`) — typographic hero, functional chat preview, and editorial
  capability index; no ornamental enrichment.
- App pages (`/chat`, `/image`, `/video`, `/archive`, `/settings`) — same
  restraint; function carries the page.

## What pages MUST share

The historical bullets below describe earlier implementation decisions. For
current work, the `Current visual contract - local workbench` section above and
the live tokens in `src/app/globals.css` take precedence.

- The `Logomark` glyph in the shared studio badge, with no character animation.
- The monochrome Coral token family (ink/paper base and restrained coral
  highlighter) and its contrast-safe text variants.
- Geist Sans + Geist Mono.
- The `.btn` / `.btn--outline` system.
- Left-clustered product nav (wordmark, then five links: chat/images/video/
  archive/settings; active route shown by a coral underline), with the theme
  toggle at the far edge. No centered pill container and no sign-in. Desktop
  only, no mobile fallback — phone users get the native `jinx-mobile` app;
  see the mobile-nav changelog entry and AGENTS.md's "Mobile companion app"
  section.
- Image and video workbenches use the shared compact installed-only model
  picker; model downloads and catalog details live in Settings, not in
  generation controls.
- Chat uses the same installed-only principle in the composer, surfaced as a
  compact searchable model picker that persists the chosen Ollama model per
  conversation. Settings owns pulls and the default used when a new
  conversation is created.
- Ft2 quiet single-line footer with a small local-mode signal.
- The homepage may keep one deadpan copy aside as a voice detail; app
  workbenches do not repeat explanatory asides above their controls.

## What pages MAY differ on

- Section rhythm/composition within the page-type family.

## Exports

Not emitted this pass — token values live directly in `src/app/globals.css`.
