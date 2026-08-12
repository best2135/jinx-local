# Jinx interface system

The reference bundle supplied for this project is the visual authority:
`DESIGN.md`, `tokens.json`, `variables.css`, and `theme.css`. Jinx adapts that
system to a local AI workspace while preserving its own product flows and code.
No Linear source, assets, or component markup are copied.

## Direction: midnight precision

Jinx should feel like a compact technical instrument: black canvas, quiet
layered surfaces, crisp hairlines, restrained type, dense but readable controls,
and one unmistakable action per view. Hierarchy comes from alignment, spacing,
contrast, and content—not nested cards, decorative backgrounds, or oversized
marketing typography.

## Foundations

- Dark is the default. Its canonical palette is `#08090a` (canvas), `#0f1011`
  (persistent chrome), `#161718` (editable/elevated surfaces), `#23252a`
  (hairlines and hover), and `#383b3f` (strong boundaries).
- Text uses `#ffffff`, `#d0d6e0`, `#8a8f98`, and `#62666d` by hierarchy.
- Electric periwinkle `#9ca7ff` is limited to the active indicator, focus, and
  the single primary action. It is never a decorative wash or generic status
  color.
- Status colors are separate: green `#27a644`, red `#eb5757`, and teal
  `#02b8cc`. A complete neutral light mapping remains available.
- Inter Variable is the interface and prose family. JetBrains Mono is the
  Berkeley Mono substitute for model tags, sources, timestamps, job state,
  device details, shortcuts, and compact system labels.
- Interface weights are 400, 510, and 590. Do not introduce 700+ weights.
- Spacing follows a 4px base: 4, 8, 12, 16, 20, 24, 32, 40, 48.
- Radii are 2px for detail, 4px for badges, 6px for controls/fields, 12px for
  bounded panels, and full only for actual pills/circles.
- Ordinary content has no drop shadow. Floating menus and dialogs use the two
  defined elevation tokens. Persistent controls do not translate or scale on
  hover.
- Motion is 120–180ms opacity or 2–4px surface movement and always respects
  `prefers-reduced-motion`.

## Structure

- Workspace routes use a compact, labelled sidebar and a 44px route bar. The
  public landing route uses separate centered navigation without app chrome.
- Page layouts are route-specific. Settings uses a local index and a divided
  configuration canvas; Chat gives most of the frame to conversation; Image and
  Video use a control column and dominant media stage.
- Regions use one boundary. Internal hierarchy uses hairlines, alignment, and
  whitespace—not cards nested inside cards.
- Below 768px the desktop sidebar is replaced by the horizontal route strip.
  Settings navigation becomes horizontal and Chat sessions remain a drawer.

## Typography and controls

- Page display: up to 48px, 590 weight, tight tracking. Work-view title: 24px.
  Section title: 20px. Component title: 15px. Body: 14–15px.
- Labels are sentence case. Uppercase mono is reserved for true system indices
  and metadata such as `01`, `LOCAL`, a job state, or a model source.
- Inputs use the Obsidian editable surface, 1px boundary, 6px radius, and a
  clear focus state. Validation appears in reading order near the field.
- Primary buttons use electric periwinkle with black text. Secondary controls remain
  neutral. A view must not present several equal primary actions.
- Standalone targets remain at least 44px. Compact 32–36px controls are allowed
  only within a larger reachable row or desktop toolbar.

## Route contracts

- **Chat:** assistant output is primarily unboxed reading content; user messages
  are compact. Code, media, and tool output may be bounded. Composer is one
  joined surface with status above its toolbar.
- **Image / Video:** one workbench boundary, one control column, one divider,
  one dominant stage. Generation state must survive navigation.
- **Archive:** media supplies the visual weight. Preview, download, and delete
  work with keyboard, touch, and screen readers.
- **Settings:** desktop uses a left page index plus a divided control center.
  Assistant, Models, and Devices are flat sections. Pairing expands inline and
  the sticky save surface appears only while dirty, saving, or failed.
- **Homepage:** a centered, single-focus introduction with direct entry to Chat
  and Studio. It has no workspace sidebar, product-preview mockup, numbered
  sections, or split-screen template composition.

## Engineering guardrails

The visual system must never rewrite API contracts, FastAPI routes, persistence,
Ollama/ComfyUI workflows, session behavior, pairing, archive behavior, or
navigation-persistent generation state. Preserve native dialog behavior,
keyboard semantics, focus restoration, theme persistence, and reduced motion.

Tokens live in `src/app/styles/tokens.css`; shared primitives live in
`src/app/styles/primitives.css` and `src/components/ui/`. Feature-specific
layout remains close to its component. Do not create page-specific override
stacks, reintroduce a generic Card abstraction, or add a UI dependency without
a demonstrated recurring need.
