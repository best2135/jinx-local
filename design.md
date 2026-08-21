# Jinx UI contract

This repository is not managed by Hallmark and does not use a Hallmark theme.
The visual source of truth is shadcn/ui (`components.json`, `src/components/ui/*`)
plus the token layer in `src/app/globals.css` and the interaction rules below.
Do not reintroduce Coral, decorative theme systems, hand-rolled `.btn`/`.card`/
`.field-control`-style utility classes, or one-off page styling.

## Product direction

Jinx is a local AI workspace for conversation, image generation, video
generation, archive review, and device/model settings. The UI should feel like
a calm, capable tool: content first, obvious state, compact controls, and no
marketing language inside workbenches.

The interaction principles are informed by OpenAI's public Apps SDK UI
guidance: use the lightest surface that supports the task, keep primary actions
clear, make rich media expandable, preserve user edits, and provide accessible
states for loading, error, and selection. These are principles, not a copy of
OpenAI branding or layout.

The shared shell takes interaction cues from the current
[Open WebUI](https://github.com/open-webui/open-webui) project: a compact
workspace rail, route-level content, a quiet top bar, and a joined composer.
Open WebUI is a visual/interaction reference only; Jinx remains a Next.js
wrapper over its own local Ollama, ComfyUI, SQLite, archive, and pairing APIs.

## Component system

Every interactive primitive (buttons, inputs, dialogs, menus, tabs, etc.)
comes from shadcn/ui, generated into `src/components/ui/` and never hand-
edited beyond what a task specifically requires. This project uses shadcn's
`radix-nova` style with a `neutral` base color and `lucide-react` icons
(`components.json` is the source of truth for these choices — do not run
`shadcn init` again or change its style/baseColor without updating this file).
Radix primitives (via the unified `radix-ui` package) sit underneath: Popover
for the model picker, AlertDialog for confirmations, Dialog for the settings
shell and archive preview, DropdownMenu for session actions, Tabs for the
character context panel, Accordion only for optional model pulls and
revoked-device details, RadioGroup for the pairing network choice, and Command
(`cmdk`) for the model picker's search list. Settings navigation is a simple
searchable list, not a tab strip or setup wizard.

Icons are lucide-react exclusively — no hand-drawn inline SVGs. `Logomark.tsx`
is the one deliberate exception (the app's own mark, not a generic icon).

**One documented exception**: `CharacterContextPanel.tsx`'s outer slide-in
panel does **not** use shadcn's `Sheet`. Sheet wraps Radix Dialog, which is
portal-rendered to `document.body`, viewport-fixed, and modal by default
(traps focus, blocks the rest of the page). This panel is mounted inside
`ChatClient.tsx`'s `relative` chat-panel card and is deliberately non-modal on
desktop — `absolute inset-y-0 right-0` scoped to that card, with a dimming
backdrop-to-close button appearing only at `lg:hidden` so the rest of the chat
stays usable beside it on larger screens. Its internals (tabs, forms) are
still built from shadcn primitives (`Tabs`, `Input`, `Textarea`, `Button`).
Don't "fix" this to use Sheet — that would turn it into a full viewport-edge
modal drawer and break the non-modal desktop behavior.

**Button sizing**: a global `button, .action-target { min-width/min-height:
2.75rem }` rule (44px) in `globals.css` sits on top of shadcn's own button
sizes, which are natively more compact (28–36px depending on `size`). This is
deliberate — a stated accessibility floor, not a bug — every button in the
app renders at least 44×44px regardless of its shadcn `size` prop. Confirmed
by measuring actual rendered button heights across the app; keep this rule
unless a future decision explicitly changes the tap-target policy.

## Visual system

- **Palette:** shadcn's neutral OKLCH tokens (`--background`, `--foreground`,
  `--card`, `--popover`, `--primary`, `--secondary`, `--muted`, `--accent`,
  `--destructive`, `--border`, `--input`, `--ring`, plus the `--sidebar-*`
  set) — light values in `:root`, dark values in `:root[data-theme="dark"]`.
  Use Tailwind's generated utilities (`bg-background`, `text-muted-foreground`,
  `border-border`, `text-destructive`, etc.), never a raw `var(--...)` unless
  writing plain CSS. No coral, amber, neon, gradients, texture, or colored
  full-bleed cards.
- **Dark mode:** driven by a `data-theme="light"|"dark"` attribute on
  `<html>`, **not** shadcn's usual `next-themes` + `.dark` class convention —
  this repo does not depend on `next-themes`. `layout.tsx`'s inline pre-paint
  script sets the attribute before first paint (reading `localStorage`, then
  `prefers-color-scheme`) to avoid a flash of the wrong theme;
  `ThemeToggle.tsx` mirrors that logic at runtime. `globals.css`'s
  `@custom-variant dark (&:is([data-theme="dark"] *));` retargets Tailwind's
  `dark:` variant to match this attribute instead of a `.dark` class — if you
  ever add a component whose `dark:` utilities aren't taking effect, this is
  the line to check first.
- **Typography:** Geist Sans for the interface, Geist Mono for compact labels
  (`font-mono text-xs uppercase tracking-wide` is the standard "eyebrow"/
  status-label pattern, replacing the old `.eyebrow`/`.mono-label` classes),
  and the existing narrow reply-prose exception (`font-reply`, Inter, chat
  markdown output only). Use sentence case for functional headings and labels.
- **Surfaces:** shadcn's `Card` for boxed content; 12px–14px corners by
  default (`rounded-xl`/`rounded-lg`), very soft elevation
  (`ring-1 ring-foreground/10`) only where a surface is actually layered.
  Avoid cards inside cards and decorative offset shadows.
- **Controls:** 44px minimum targets (see "Button sizing" above), explicit
  labels, clear focus, and one primary action per task. The model selector
  (`InstalledModelPicker.tsx`) is a Popover+Command combobox — Radix handles
  viewport collision/flip and portal rendering, so it can never be clipped by
  a workbench card; `menuPlacement` ("above"/"below"/"auto") maps to Radix's
  `side` prop with `avoidCollisions` left on.
- **Motion:** short opacity/position transitions only. Every animation must
  respect `prefers-reduced-motion` and must never delay a task.

## Page rules

- `/chat` is a conversation workspace: on desktop (`md` and up) the session
  list (new/search/history) lives inside the widened `AppRail`, not as a
  column inside the page itself — matching the merged nav+history rail seen
  in Manus/Grok/ChatGPT. `AppRail.tsx` widens from `w-[4.25rem]` (icon-only)
  to `w-[19rem]` while expanded, showing the route icons as a compact top
  strip and rendering `ChatClient.tsx`'s session list below them. Expansion
  defaults to on for `/chat` and off elsewhere, but a manual toggle button
  (under the logo, `PanelLeftClose`/`PanelLeftOpen`) lets the user override
  that default on any route; the override is persisted in `localStorage`
  (`jinx:rail-expanded`) and then wins on every route until toggled again.
  The horizontal icon-strip-plus-portaled-session-list layout only renders
  when `expanded && isChatRoute` — collapsing the rail while on `/chat` falls
  through to the same vertical icon-only nav every other collapsed route
  uses, rather than trying to lay out that strip at 4.25rem width. That
  session list is owned entirely by `ChatClient.tsx` (all its state/handlers
  stay there); it reaches the rail via `ChatRailSlot.tsx`, a small context
  that hands `AppRail` a DOM node to register and `ChatClient` a node to
  `createPortal` its session-list JSX into — AppRail never owns chat-session
  state. Below `md`, the rail is hidden entirely (as it always was) and
  `ChatClient` renders the same session-list JSX inline instead, above the
  chat panel, via `useMediaQuery("(min-width: 768px)")`
  (`src/lib/use-media-query.ts`) choosing one placement or the other — never
  both at once, which is what keeps `#chat-sessions-heading`/
  `#conversation-search` from colliding. Messages stay in the center, composer
  anchored at the bottom; the composer is a single surface with model and
  visual controls inside it. Its plus menu is intentionally local-only: add
  photos and files, choose an image from Archive, or enter Create image mode;
  external web/search/connectors do not belong in this workflow. Attached
  image previews and a small Create image/Edit image badge keep the inferred
  mode visible without turning the composer into a second panel. The image
  model picker appears in the same toolbar only when a visual action is
  active, while the existing chat model picker remains independent. The
  message thread keeps a custom `role="log"`
  scroll-anchored container (no shadcn equivalent) and React's
  `ViewTransition` for message enter animation — don't replace either.
- `/image` and `/video` are control-panel-plus-canvas workbenches, not two
  floating cards: a narrow (~380px) borderless controls column on the left
  (prompt is the visually dominant field) separated from the canvas only by
  a `border-r` (desktop) or `border-b` (stacked mobile), never a `Card`. The
  output side is a `flex-1` canvas — a soft `bg-muted/40` surface with no
  border, no card chrome — that fills the remaining width and stretches to
  the page's available height (via `.app-page`'s existing `min-height: 100%`
  plus `flex-1` down the tree) so it doesn't end in an empty region on tall
  viewports. Canvas states share one consistently-sized frame so switching
  between them doesn't jolt the layout; a quiet `font-mono` "Output" label
  plus a small dot+text status sits above the frame, sourced from real job
  status (`useGeneration().image`/`.video`), not a synthetic label. A
  finished render gets an artifact-style metadata line (model, and for
  images resolution/completion time; for video the clip count when clips
  were joined) and an action row (Open / Save / Regenerate, plus Animate on
  `/image` only) below it, all built on functionality that already existed
  (the same data-URI/result-endpoint download, and `generate()`/
  `video.setSourceImage` calls the page already made) — don't wire an action
  with no real handler behind it. Do not add an explanatory hero above the
  controls.

  `/image`'s model/resolution and future generation settings — seed, steps,
  sampler, guidance, aspect ratio — sit in a small-label `grid-cols-2`
  cluster below the prompt so new fields tile in without redesigning the
  panel; image canvas states are idle/queued/generating/error/cancelled/
  ready.

  `/video`'s "join several short clips" option is a plain checkbox row (no
  nested card) with muted helper text and a clips-count field that only
  appears once checked; the model picker is preceded by a visible "Model"
  label and shows a short form in the trigger (e.g. "Wan 2.2 14B ·
  Lightning", via `ModelPicker`'s `shortVideoLabel`) with the full registry
  label still available via `title` and in the finished-render metadata
  line. Video canvas states are idle/queued/preparing/generating/stitching/
  error/cancelled/done, derived from the job's real `status`/`statusText`
  (`api/video_models.py`'s "enhancing prompt…"/"clip N/M"/"joining
  clips…") — there is no distinct "loading model" signal from ComfyUI to
  show, so don't invent one. Clip progress (`ProgressBar`, reused from the
  model-download UI) shows real 0–1 progress during a joined render and
  falls back to its indeterminate state for a single, non-chained render.
- `/archive` is a simple media library with a responsive grid of `Card`s, a
  `Dialog`-based preview, download, and delete actions.
- `/settings` is a focused settings dialog over the current workspace, modeled
  on desktop application settings: the app remains visible but dimmed behind a
  centered, wide panel with a left navigation pane and one selected section in
  the right pane. The dialog closes with Escape, the close control, or the
  backdrop and returns to `/chat`; preserve the section in `?section=` for deep
  links. The left pane contains a search field and compact labeled navigation
  for `General`, `Models`, `Devices`, and `System`. The right pane owns the
  scroll position and uses generous heading rhythm plus one-level bordered
  setting groups. Do not add onboarding chrome, assistant branding, a helper
  column, or nested cards.

  `General` owns the optional system prompt and a link to the per-conversation
  context panel (personas, memories, and lorebooks). Do not foreground the
  assistant name or tagline. `Models` puts the default chat, image, and video
  selectors in one consistent group, then lists downloadable image/video
  models as flat rows with friendly names, installed state, technical details,
  and real download progress. `Devices` owns pairing, route choice, active
  devices, and revoked devices. `System` owns read-only local service, GPU,
  and model-library health. Keep save state visible only when the form is
  dirty, saving, saved, or errored.

  On narrow screens, the dialog fills the viewport with a compact top
  navigation strip and a scrollable selected section while the same close and
  deep-link behavior remains intact. Do not add fake settings for capabilities
  that have no existing handler or API.
- `/code` is a focused local coding workspace, not a dashboard or a VS Code
  clone. Its layout is an editor grid: a lazy file explorer on the left, the
  Monaco editor in the center, an optional Jinx assistant on the right, and a
  collapsible PTY terminal along the bottom. The assistant receives only the
  active/selected/referenced files and an intentional tail of terminal output;
  it proposes hash-guarded diffs that the user explicitly applies. It never
  runs AI-generated commands or writes files behind the user's back.

  Workspace paths are always relative to the configured `JINX_WORKSPACE_ROOT`
  mount. Docker maps `JINX_WORKSPACE_HOST_ROOT` to `/workspaces`; SQLite stores
  only the relative project path, never an arbitrary host path. Every file
  operation normalizes and re-checks the path under that selected project.
  The terminal is upgraded with a short-lived, one-time WebSocket token so
  the browser does not receive the internal FastAPI secret. Keep the Code
  screen compact, use separators instead of nested cards, and preserve the
  collapsible assistant/terminal states on narrow layouts. On narrow screens,
  Jinx opens in a bounded assistant drawer rather than removing the assistant
  entirely. Terminal output is captured locally but is sent to the assistant
  only when the user explicitly enables its context option. The explorer may
  switch to the bounded local project index for symbol/reference search; the
  index is opt-in, incremental, and never an embedding or cloud service.
  Git status/history is read-only. Detected package/Make/Python tasks are
  copyable suggestions, never commands executed by Jinx. Multiple terminal
  tabs remain explicit user-owned PTY sessions. Optional diagnostics and
  completions use only owner-configured local language servers; a missing
  server is a quiet unavailable state, not a reason to block editing.

  Chromium's File System Access API may provide a native-folder fallback when
  the configured mount is unavailable. Native editing remains hash-guarded,
  but server-side indexing, PTY sessions, and language services stay disabled
  until the project is opened inside the configured mount. Assistant plans and
  command suggestions are display-only, and every proposed edit still needs
  an explicit user review and apply action.
- The shared shell uses a compact desktop rail (`AppRail.tsx`) for route
  navigation and keeps the existing horizontal `HeaderNav.tsx` links as a
  small-screen fallback. Do not re-add a persistent footer that reduces the
  chat work area.
- `/` is the browser-facing marketing front door, not a workspace page — it is
  the one route `AppChrome.tsx` renders outside the `AppRail`/`Header`
  workspace shell entirely, under its own minimal `LandingHeader.tsx` (logo,
  a few route links, theme toggle, one primary "Open Jinx" CTA). It may
  explain the product briefly, but it must send users into a task quickly
  (one strong primary CTA, not a row of equally-weighted buttons).
  **`/` is also the one documented exception to "no gradients/full-bleed
  color/decorative illustration"**: its hero band (`LandingHeader.tsx` +
  `page.tsx`'s hero `<section>`) is deliberately a fixed dark band
  (`bg-neutral-950`, literal white text/border utilities, not semantic
  tokens) regardless of the app's own light/dark toggle, carrying
  `ParticleField.tsx` — a small canvas pointer-reactive particle field —
  as its background, referencing the marketing pages of LM Studio/Gemini the
  product direction was explicitly modeled on. Below the hero, a framed
  "window chrome" preview of the real chat UI (`AppPreviewFrame` in
  `page.tsx`, hand-built from the same tokens/components as the real app —
  not a screenshot, so it never risks leaking real conversation data) mirrors
  LM Studio's screenshot-under-the-fold pattern, then the page reverts to
  normal theme-aware surfaces for the capability list. This exception is
  scoped to `/` only — never reuse `bg-neutral-950`/literal white utilities
  or `ParticleField` inside any workspace page. `ParticleField` skips its
  animation loop and renders one static frame under
  `prefers-reduced-motion: reduce`, per the motion rule below.

## Engineering constraints

The redesign is presentation-only. Preserve API routes, local-only behavior,
model persistence, chat/session state, generation polling, archive storage,
and pairing flows. Prefer shadcn/Radix primitives (`src/components/ui/*`)
over hand-rolling a new interactive component — that's the whole point of
this system now. Keep bespoke layout classes only where there's genuinely no
shadcn equivalent (`.chat-workspace`, `.chat-panel`, `.chat-composer*`,
`.chat-markdown`, `.app-shell`/`.app-frame`/`.app-column`/`.app-main`/
`.app-page`) — all retargeted onto the new tokens; don't reintroduce the old
`--color-paper`/`--color-ink`/`--color-rule`/etc. token names, which were
fully removed. Keep the stylesheet small and avoid page-specific override
stacks.
