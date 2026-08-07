# Jinx UI contract

This repository is not managed by Hallmark and does not use a Hallmark theme.
The visual source of truth is the token layer in `src/app/globals.css` and the
interaction rules below. Do not reintroduce Coral, decorative theme systems, or
one-off page styling.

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

The shared shell now takes interaction cues from the current
[Open WebUI](https://github.com/open-webui/open-webui) project: a compact
workspace rail, route-level content, a quiet top bar, and a joined composer.
Open WebUI is a visual/interaction reference only; Jinx remains a Next.js
wrapper over its own local Ollama, ComfyUI, SQLite, archive, and pairing APIs.

## Visual system

- **Palette:** neutral white/grey in light mode and charcoal in dark mode. A
  restrained blue-grey token is used only for focus rings, links, and status
  copy. No coral, amber, neon, gradients, texture, or colored full-bleed cards.
- **Typography:** Geist Sans for the interface, Geist Mono for compact labels,
  and the existing narrow reply-prose exception. Use sentence case for
  functional headings and labels.
- **Surfaces:** one-pixel rules, 9–14px corners, and very soft elevation only
  where a surface is actually layered. Avoid cards inside cards and decorative
  offset shadows.
- **Controls:** 44px minimum targets, explicit labels, clear focus, and one
  primary action per task. Model selectors are one joined control with a
  searchable installed-only menu; menus are portal-positioned against the
  viewport so they cannot be clipped by a workbench card. Chat chooses an
  automatic side while image and video prefer dropping below their trigger.
- **Motion:** short opacity/position transitions only. Every animation must
  respect `prefers-reduced-motion` and must never delay a task.

## Page rules

- `/chat` is a conversation workspace: sessions on the left, messages in the
  center, composer anchored at the bottom. The composer is a single surface;
  model and visual controls stay inside it.
- `/image` and `/video` use the same two-column workbench: prompt/model
  controls on the left, a large output stage on the right. Do not add an
  explanatory hero above the controls.
- `/archive` is a simple media library with a responsive grid, readable
  metadata, preview dialog, download, and delete actions.
- `/settings` is a labeled form with anchored sections for the assistant,
  model management, and paired devices. Keep save state visible without
  covering the work.
- The shared shell uses a compact desktop rail for route navigation and keeps
  the existing horizontal links as a small-screen fallback. Do not re-add a
  persistent footer that reduces the chat work area.
- The homepage may explain the product briefly, but it must send users into a
  task quickly and must not invent decorative illustrations.

## Engineering constraints

The redesign is presentation-only. Preserve API routes, local-only behavior,
model persistence, chat/session state, generation polling, archive storage,
and pairing flows. Prefer shared tokens and existing primitives over adding a
new UI dependency. Keep the stylesheet small and avoid page-specific override
stacks.
