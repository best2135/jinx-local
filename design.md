# Jinx UI contract

Jinx is not managed by Hallmark and does not use Hallmark, Coral, or a copied
product theme. Its visual source of truth is the semantic token layer in
`src/app/styles/tokens.css` and the interaction contract below.

## Direction: local instrument

Jinx is a dark-first local AI workspace. It should feel like a precise
workstation: near-black canvas, restrained layered surfaces, readable output,
compact controls, hairline structure, and technical detail only where it helps
the task. Conversation and generated media provide the visual character.

The Refero Linear reference informs density, hierarchy, and restraint. It does
not supply Jinx branding, layouts, typography, component markup, lime color, or
product imagery. Open WebUI remains an interaction reference only. Jinx keeps
its own Next.js presentation and local Ollama, ComfyUI, SQLite, archive, model,
pairing, and device behavior.

## Foundations

- Dark is the primary presentation, with a complete light mapping.
- Geist Sans is the only interface/prose family. Geist Mono is reserved for
  model tags, sources, timestamps, job state, device detail, and shortcuts.
- Sentence case is normal. Uppercase mono is reserved for genuine system
  metadata, not section decoration.
- Colors are semantic: canvas, layered surfaces, four border strengths,
  primary/secondary/tertiary text, focus/accent, and distinct info, success,
  warning, and danger states.
- Blue-grey is for focus, links, selection detail, and information. It is not
  an error color or a decorative brand wash.
- Spacing uses a 4px base. Radii are 2px, 6px, 8px, 12px, and full only.
- Regular content does not float. Shadows belong only to menus, drawers, and
  dialogs. Persistent controls never jump or scale on hover.
- Motion lasts 120–180ms and is limited to opacity or 2–4px entry movement.
  `prefers-reduced-motion` is mandatory.

## Surface hierarchy

- The canvas carries ordinary page content without an enclosing card.
- `surface` bounds persistent workspaces such as Chat and generation.
- `surface-subtle` identifies editable or interactive regions.
- `surface-raised` is limited to floating menus, drawers, sticky dirty state,
  and dialogs.
- Large regions get one boundary. Internal hierarchy uses spacing and 1px
  separators rather than nested cards.
- Selected state combines a surface change with an edge or marker and never
  depends on color alone.

## Typography and controls

- Homepage display: 40–52px / 1.02, weight 600.
- Page title: 28/34, weight 600. Section title: 20/26, weight 600.
- Component title: 15/20, weight 600. Body: 14/21. Reply body: 15/24.
- Labels and captions: 12px. Technical metadata: 11/16 mono.
- Assistant prose targets 70–76 characters per line.
- Compact inline controls are 32px only inside a 44px row; desktop controls
  are 36px, fields and primary actions 40px, and standalone targets 44px.
- One task has one high-emphasis action. Primary actions use neutral contrast,
  not a loud accent color.
- Status and validation text must appear in reading order near its control.
  Never wedge an error pill beside a model trigger.

## Shell and responsive behavior

- Desktop navigation is a 56px rail. The route bar is 44px and shows current
  context, one quiet local-state indicator, and theme control.
- Below 768px the rail is replaced by the horizontally scrollable route strip.
- Below 1024px the Chat session list is a drawer so conversation stays primary.
- Each route owns its density and scroll region. Do not use a universal centered
  card layout or reintroduce a footer that reduces workbench height.
- Preserve pre-paint theme initialization and `suppressHydrationWarning`.

## Route patterns

- Chat: compact right-aligned user bubbles; assistant replies are unboxed,
  readable output. Code, media, and tool output receive their own bounded
  surfaces. Composer is one joined surface with a full-width status row.
- Image and Video: one workbench boundary, a 320–360px control column, one
  separator, and a dominant media stage. Narrow screens stack controls above a
  useful-height stage.
- Archive: generated media carries the hierarchy. Empty state sits on canvas;
  preview, download, and delete stay keyboard and touch accessible.
- Settings: one readable column of Assistant, Models, and Devices. No tutorial
  steps, quick-start sidebar, or repeated privacy slogans. Sticky save appears
  only when dirty, saving, or errored. Pairing expands inline.
- Homepage: concise orientation and direct task entry; display type is capped at
  52px and decorative marketing illustrations are not invented.

## Engineering constraints

The redesign is presentation-only. Preserve all API routes, contracts,
business handlers, persistence, model workflows, navigation-persistent
generation state, pairing, theme persistence, dialog behavior, focus
restoration, keyboard semantics, and reduced-motion behavior.

Shared primitives are created only for multiple real consumers. Do not add a
generic Card replacement or a new UI dependency. Keep global styles split by
responsibility under `src/app/styles/`; feature-specific layout stays with its
component utilities. The development design-system harness is excluded from
production navigation and resolves to not-found in production.
