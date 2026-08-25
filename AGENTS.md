<!-- codex-workflow-id: viettran-edgeAI/codex_workflow -->
<!-- codex-workflow-managed-start -->
# AGENTS.md

## Project Context


## Design Principles

- Keep modules cohesive, interfaces explicit, coupling minimal, and behavior
  testable, replaceable, and reusable.
- Define proportionate acceptance and verification before implementation. Keep
  related tests cohesive; never weaken coverage, assertions, or failure
  visibility to save time or tokens.
- Preserve unrelated user work and use verified facts in durable documentation.

Project personalization and project-local instructions are in protected regions
at the end of this file. They override conflicting workflow defaults, but not
higher-level instructions.

## Working State

- `deployment state`: planning or executing a broad, possibly multi-session
  deployment plan.
- `leaf state`: work outside that plan, including general questions and small,
  bounded edits or operations.

## Project Documentation

The durable project documents are under `agent_docs/`:

- `project_overview.md`: goals, architecture, workflow, and major decisions.
- `project_core_tech.md`: concise special technology or architecture notes.
- `project_structure.md`: layout, modules, components, and ownership.
- `project_progress.md`: goal, overall progress, current position, next milestone.
- `project_diary.md`: lasting decisions, discarded approaches, and lessons.
- `latest_session_work.md`: detailed handoff evidence and continuation point.
- Module-specific documents, when present.

`project_progress.md` and `latest_session_work.md` may be edited only in
`deployment state` or when the user explicitly requests it. The main agent owns
them during normal execution. During automatic deployment closure, the single
`end_of_session` worker owns reconciliation of the complete documentation
framework; no other worker participates in that closure update.

Keep raw logs, temporary reasoning, and short-lived checkpoints out of durable
documents. Never delete a main project document without warning the user and
receiving a second explicit confirmation.

## Route Selection

There are three routes:

- **Light**: leaf-state work. The main agent works directly; no subagents.
- **Medium**: deployment-state work performed by the main agent. Explorer and
  the dedicated End-of-Session worker are the only subagent exceptions. Read
  `~/.codex/codex_workflow/medium_route.md`.
- **Heavy**: deployment-state work orchestrated through specialized workers.
  Read `~/.codex/codex_workflow/heavy_route.md`.

The user selects the route for the session. If unspecified, use Light; do not
infer Medium or Heavy. Light implies `leaf state`; Medium and Heavy imply
`deployment state` only for substantive work. Their direct fast path remains
`leaf state`. Keep the selected route until the user changes it or the session
ends.

## Context Loading

- In Light, inspect only material needed for the current task.
- Before initializing deployment state, classify the request. Questions and
  small or odd bounded tasks use the direct main-agent fast path even when
  Medium or Heavy is selected: call no worker, including Explorer and
  `end_of_session`, and produce no worker statistics.
- For every substantive Medium or Heavy deployment, read the selected route and
  `explorer_companion.md`, then initialize or reuse the single persistent
  Explorer.
- Give Explorer the session goal, known constraints, investigation questions,
  and boundaries. It reads the foundational project documents and relevant
  repository context, then returns the planning brief defined in its contract.
- In Medium, the main agent uses that brief to narrow its direct implementation
  inspection. In Heavy, Explorer is the default gateway for repository,
  architecture, dependency, and external research; the main agent normally
  consumes the brief rather than repeating discovery.
- The main agent may inspect any critical source or evidence, but should do so
  only when it materially affects a decision, resolves uncertainty or
  contradiction, or validates a high-risk integration boundary.
- Resolve stale or conflicting project status with targeted evidence. Load only
  relevant module documentation and avoid replaying raw logs, large diffs,
  directory listings, or complete source files into the main context.
- Before the final response that completes, pauses, or blocks each substantive
  Medium or Heavy deployment, run the automatic handoff defined in
  `end_of_session.md` exactly once. Its worker inherits recent main-agent
  context and performs the complete documentation-framework update. The
  handoff is not a user command.

## Platform Paths

Workflow documents use `/` as a platform-neutral separator. Translate paths to
the current operating system and shell when running filesystem commands.
<!-- codex-workflow-managed-end -->

<!-- codex-workflow-project-personalization-start -->
<!-- codex-workflow-project-personalization-end -->

<!-- codex-workflow-project-local-instructions-start -->
<!-- BEGIN:nextjs-agent-rules -->
# This is NOT the Next.js you know

This version has breaking changes — APIs, conventions, and file structure may all differ from your training data. Read the relevant guide in `node_modules/next/dist/docs/` before writing any code. Heed deprecation notices.
<!-- END:nextjs-agent-rules -->

# jinx-web

Next.js (16, App Router, TS, Tailwind v4) frontend + a self-contained FastAPI
backend (`api/`) wrapping multiple local AI models behind one interface:
chat, image generation, and video generation, plus an archive of past
generations and a settings page for the assistant's name/system prompt.
Fully standalone — no dependency on any sibling repo — and local-first: chat
inference only ever calls a local Ollama server, and image/video generation
renders through a local ComfyUI instance. No cloud LLM/image APIs are called.
Opt-in internet tools can send search queries, requested public page URLs, and
MCP tool arguments/results over the network, but they are disabled by default
and all inference remains local. The
whole stack (`web`, `api`, `ollama`, `comfyui`) ships as one Docker Compose
bundle — see `compose.yaml` and "Deploy topology" below.

Every image/video prompt is rewritten by the local Ollama model before it
reaches ComfyUI — `api/prompt_enhancer.py`, called unconditionally from
`image_models.py`/`video_models.py`'s job workers (plain `/image`, `/video`,
`/video/chain`, the upscale re-prompt, and chat visuals' auto-written scene
prompt all go through it). There is no setting to turn this off. It calls the
same local Ollama server chat uses, but a pinned model (`qwen3.5:9b`,
hardcoded as `prompt_enhancer._ENHANCER_MODEL`) rather than whatever chat
model the user has selected — deliberately, so it doesn't drift if that
selection changes — so the fully-local guarantee above still holds.
`prompt_enhancer._MODEL_OVERRIDES` swaps that pinned model per model_key for
cases where the aligned default would refuse/sanitize instead of rewrite —
currently just `wai_nsfw_illustrious`, routed to a locally pulled uncensored
Qwen3.5 finetune instead. `enhance_prompt(prompt, kind, model_key)`'s system
prompt selection also swaps per `kind` when overridden — `"{kind}_nsfw"` if
present in `_SYSTEM_PROMPTS` (currently `image_nsfw` and `video_nsfw`),
else the plain `kind` prompt — so an override isn't image-only: the
archive's "quick animate" (`image_to_video`, `api/operations.py`) passes
`enhancer_model_key=` the *source image's* model, not the destination video
model, so an NSFW-sourced image still gets the uncensored rewrite for its
video prompt even though no `wan22_*` checkpoint is itself NSFW-specific.
Quick animate also always requests the `wan22_i2v_lightning` model
explicitly (`ArchiveClient.tsx`'s `QUICK_ANIMATE_MODEL`) rather than falling
back to `operations.py`'s default of "first installed `image_to_video`-
capable model in `models/video.json`'s key order" (which would otherwise
land on the slower plain `wan22_i2v`) — there's no model picker on that
one-click action, so it needs an explicit choice.

Which image/video *models* are available is data, not code: `api/models/image.json`
and `api/models/video.json` (loaded by `api/model_registry.py`) list every
checkpoint the app can drive, each resolved into a ComfyUI workflow by
`api/image_models.py` / `api/video_models.py`. Adding or swapping a model is
a JSON edit + dropping the checkpoint into ComfyUI's models folder, not a
code change — see `api/models/README.md`. Currently: three image models
(`base` SDXL 1.0 — auto-downloaded by `scripts/install.sh`; `juggernaut`
Juggernaut XL; `flux` Flux.1 Dev, non-commercial license) and one video model
(`wan22`, Wan 2.2 14B text-to-video). `LOCAL_LLM_MODEL` in `api/config.py`
seeds Settings' `chat_model`, which is the default for new chats and the
fallback for legacy sessions without an explicit model. Current web chats
persist a canonical Ollama tag on `chat_sessions.model`, selected from the
compact searchable installed-only picker in the composer; switching one conversation no
longer changes every other conversation. `api/models_download.py` is the
in-app installer behind Settings' per-model "download" buttons and the
chat-model "pull" control, and also discovers installed Ollama tags for that
picker. Downloads are job-based (same pattern as `video_models.py`
— background thread + poll, since a multi-GB download or an Ollama pull
takes a while), and it's what backs the `installed`/`downloadable`/`license`
fields on `ModelInfo`. Still fully local at runtime aside from the one-time
fetch of the weights themselves (Hugging Face / Ollama's own registry).

Image LoRAs are a separate library, not duplicate base-model entries:
`api/image_loras.py` discovers files in ComfyUI's `models/loras/`, while
SQLite stores their logical id, training family, trigger words, and default
strength. Image requests carry an ordered stack of at most four logical ids;
the backend validates compatibility against each base model's `lora_family`,
restores triggers after local prompt enhancement, chains `LoraLoader` nodes,
and records a versioned plan in generation provenance. Character profiles keep
family-keyed default stacks. Settings on the PC manages metadata; both web and
paired mobile Studio can select installed compatible LoRAs. Wan Lightning
video LoRAs remain private to the video registry/workflow.

Single-tenant, no login: `src/lib/current-user.ts` exports a fixed
`LOCAL_USER_ID` used everywhere the API needs a user id. This is meant to run
on your own computer, not as a shared multi-user service — a login screen in
front of a localhost-only app was judged pure friction, not real security.

## Architecture

```
browser → jinx-web (Next.js)
            └─ Route Handlers (app/api/chat[/sessions/[id]][/stream], app/api/image,
               app/api/video[/status/[jobId]][/result/[jobId]],
               app/api/archive[/[id]][/[id]/file], app/api/settings,
               app/api/characters[/[...path]],
               app/api/models/{image,video,chat,chat-status,download[/status/[jobId]]},
               app/api/pairing/{start,complete}, app/api/devices[/[id]],
               app/api/system/health)
                 → proxy to the local FastAPI service, with X-Internal-Secret header
                                            ↓
                                  api/ (FastAPI, same repo, own venv/container)
                                            ├─ api/llm.py            → local Ollama only (chat)
                                            ├─ api/image_models.py,
                                            │  video_models.py       → local ComfyUI only, driven by
                                            │                          api/model_registry.py + api/models/*.json
                                            ├─ api/models_download.py → in-app model/weights installer (job-based)
                                            │                          + installed Ollama model discovery
                                            ├─ api/chat_store.py, db.py → SQLite (sessions + per-chat model, messages,
                                            │                          generation records, paired mobile devices)
                                            ├─ api/system_health.py  → read-only nvidia-smi + service-reachability
                                            └─ api/settings_store.py → assistant name/system prompt/hf_token/chat default
```

The browser never talks to FastAPI directly — only this Next.js server does.
`API_SHARED_SECRET` (same value in `.env.local`/`.env.docker` for both
services) is what lets FastAPI trust a request actually came from here, not
directly from the internet — this is unrelated to user auth (there isn't
any) and stays even though the login screen doesn't. See `src/lib/api.ts`
and `api/main.py`.

That secret is a server-to-server contract only — it was never meant to be
embedded in a distributed client. `src/lib/device-auth.ts` adds a second,
additive layer strictly between a client and this Next.js server: routes a
mobile client needs (chat, image, video, archive, models, system/health)
accept an optional `X-Device-Token` header — if present, it's validated
against FastAPI's `devices` table (see "Mobile companion app" below); if
absent, the request is treated as trusted local web traffic exactly as
before this existed, so the browser UI is completely unaffected. `/api/system/health`
is the one exception that *requires* a valid device token unconditionally
(`requireDevice`, not `requireDeviceOrLocal`) since it has no legacy
no-token caller to stay compatible with.

Video generation is job-based, not request/response like chat/image: `POST
/video` kicks off a background thread in `video_models.py` and returns a
`job_id` immediately (a clip takes minutes); the frontend polls
`/video/status/{job_id}` until `done`/`error`, then fetches
`/video/result/{job_id}`. `GenerationProvider.tsx`, mounted in the root
layout (not inside `/image` or `/video`'s own component tree), owns the
image/video prompt/model/result state precisely so this poll loop — and an
in-flight image fetch — survive the user navigating away mid-generation.
Every image and video generation is also persisted server-side
(`db.record_generation`) and listed on `/archive`, which can re-download or
delete past results.

## History

This was originally a companion web frontend to a private Discord bot
(`../JinxAI`), sharing its LLM-calling code via a `sys.path` hack into the
sibling repo, gated behind Discord OAuth, and defaulting to a cloud-first
fallback chain (Gemini → local Ollama → Groq for chat; ComfyUI → Pollinations
for images). All of that was deliberately stripped out to turn this into a
standalone, one-command-installable, fully local product — `api/config.py`
and `api/llm.py` are forked copies (not imports) of the relevant slice of the
old bot's `config.py`/`llm.py`, trimmed to just the local-Ollama pieces. If
you see a reference to `../JinxAI`, cloud fallback logic, or Discord OAuth
anywhere in this repo, it's stale and should be removed, not preserved.

## Mobile companion app

There is a **separate sibling repo, `jinx-mobile`**
(`git@github.com:best2135/jinx-mobile.git`, checked out alongside this repo,
e.g. `../jinx-mobile` if you're inside `jinx-web`) — an Expo/React Native +
TypeScript app that acts strictly as a **thin remote controller**. It runs
zero inference itself; every chat/image/video request it makes ends up on
the same PC running this repo's `api/`+`ollama`+`comfyui` stack. The full
architecture/protocol/UX spec lives in **`MOBILE_APP_SPEC.md`** at this
repo's root — read that before touching anything mobile-related, the same
way you'd read `design.md` before touching anything visual.

**Why a device-token layer exists at all.** Before this, the only thing
proving a request's legitimacy was `API_SHARED_SECRET`, and the only network
surface reachable from another device was this Next.js server on port 3000
(`compose.yaml`: `api`/`comfyui`/`ollama` are all Docker-internal or
loopback-only, deliberately not published — see "Deploy topology"). Rather
than publish `api`'s port or hand a phone the same secret meant to prove
"this is our own server" (which would mean anyone extracting it from the
mobile binary could hit every endpoint as any `user_id`), the phone instead
pairs with *this* Next.js server specifically, which mints and validates its
own per-device credential.

**Pairing flow**: web Settings page → "Paired Devices" section
(`SettingsClient.tsx`) → `POST /api/pairing/start` → FastAPI mints a
6-char, 5-minute code (`devices`/`pairing_codes` tables in `api/db.py`) →
rendered as a QR code (`qrcode` npm package) encoding `{host, code}`, where
`host` is read from the current request so it's correct whether you're on a
LAN IP or a Tailscale hostname. The phone scans it, hits
`POST /api/pairing/complete` directly, and gets back a one-time 32-byte
token (only its SHA-256 hash is ever stored server-side — the raw token is
unrecoverable after this single response). The phone stores it in Expo
`SecureStore`, sends it as `X-Device-Token` on every request after that.
Revocation lives in the same Settings section.

**What's implemented today**: pairing/device management (both repos), a
read-only `GET /api/system/health` (GPU/VRAM/temp via `nvidia-smi`,
container reachability, no restart/control actions — deliberately, see
`MOBILE_APP_SPEC.md`'s scope decisions), SSE chat token streaming
(`POST /chat/stream` in `api/main.py`/`api/llm.py`'s `stream_local`,
proxied at `src/app/api/chat/stream/route.ts`, consumed on mobile via
`expo/fetch` — not the RN built-in `fetch`, which can't stream a response
body — in `src/api.ts`'s `streamMessage`), and mobile screens for chat
(including a multi-session sheet — list/switch/create/delete conversations,
mirroring the web app's session sidebar, wired to session endpoints that
had been sitting unused in `src/api.ts` since pairing was first built),
image/video generation (against the existing synchronous-image /
job-based-video endpoints, same as the web app today), a generation
**archive tab** (reusing the existing `GET /api/archive` and
`GET/DELETE /api/archive/[id]` endpoints — no backend changes needed, this
client-side plumbing had been sitting unused in `src/api.ts` since pairing
was first built), and a **settings tab** (read-only assistant name/default
chat-model mirror, a manual dark-mode override persisted in `SecureStore`, and a
self-service "forget this device" action — deliberately *not* a clone of
the web Settings page's editable model-management/paired-devices-admin
sections, which stay web-only per `MOBILE_APP_SPEC.md`'s scope decisions).
The existing non-streaming `POST /chat` is untouched and still used by the
web app and by mobile on `Platform.OS === "web"` (`expo/fetch` isn't
supported there). A real installable release APK (`npm run android` in
jinx-mobile, now `expo run:android --variant release`) has also been built,
installed, and manually verified against this machine's own Ollama/ComfyUI
stack — not just run through Expo Go/a dev client.

The web Chat composer now selects an installed Ollama model per conversation.
The session API additions are backward-compatible, so current mobile clients
automatically use a model pinned from the web even though the mobile UI does
not yet expose its own selector. Until that follow-up lands, mobile's model
label should be treated as the Settings default, not authoritative provenance
for the active conversation.

On desktop, the session list (new/search/history) lives inside `AppRail`
itself rather than as a separate column inside `/chat` — `AppRail.tsx` widens
from icon-only to a full rail only while on `/chat`, and `ChatClient.tsx`
portals its (unchanged) session-list JSX into a slot AppRail exposes via
`ChatRailSlot.tsx`. Below `md`, `ChatClient` renders that same JSX inline
instead, chosen by an actual `matchMedia` check rather than CSS hiding, so
only one placement is ever mounted at a time. See `design.md`'s `/chat` page
rule for the full mechanism.

`AppRail` also has a manual expand/collapse toggle (`PanelLeftClose`/
`PanelLeftOpen` button under the logo), independent of the route-based
default described above. Until the user has toggled it once, the rail still
defaults to expanded-on-`/chat`/collapsed-elsewhere; after the first toggle,
that explicit choice (persisted in `localStorage` under
`jinx:rail-expanded`, read post-mount like `ThemeToggle`'s `data-theme`
sync, to avoid an SSR mismatch) wins on every route until toggled again. The
chat-route horizontal icon strip (the widened rail's nav row, portaling the
session list below it) is sized for the expanded width only — it renders on
`expanded && isChatRoute`, not `isChatRoute` alone, so collapsing the rail
while on `/chat` correctly falls through to the same vertical icon-only nav
every other collapsed route uses instead of overflowing a 4.25rem rail with
4 fixed-width icons (a regression once shipped and fixed the same session).

The browser root (`/`) is a marketing landing page, not the app itself — Jinx
is meant to feel like an app you open (chat/image/video/archive/settings),
not a website you browse. `AppChrome.tsx` (mounted once in `layout.tsx`)
branches on `pathname === "/"`: everywhere else renders the usual
`AppRail`/`Header` workspace shell, but `/` instead renders under
`LandingHeader.tsx`, a minimal marketing top bar (logo, a few route links,
theme toggle, one primary "Open Jinx" CTA into `/chat`) with no rail, no
`SystemHealthWidget`, no workspace chrome at all. Modeled directly on
reference screenshots of LM Studio's and Gemini's marketing pages: the hero
(`LandingHeader.tsx` + `page.tsx`'s hero section) is a fixed dark band
(hardcoded `bg-neutral-950`/white text, not the app's semantic tokens, so it
looks the same regardless of the light/dark toggle) with `ParticleField.tsx`
— a small canvas particle field that springs away from the pointer, the
"draggable" effect referenced from Gemini's page — as its background, and a
hand-built "window chrome" preview of the real chat UI below the fold
(`AppPreviewFrame` in `page.tsx`) mirrors LM Studio's product-screenshot
placement. That preview is hand-built from the same components/tokens as the
real app, deliberately not an actual screenshot — screenshotting the live
dev instance would risk baking real conversation history into a public-facing
asset. `ParticleField` reads `prefers-reduced-motion` itself and renders one
static frame instead of animating; when changing it, note that setting
`canvas.width`/`.height` clears the pixel buffer, and `ResizeObserver.observe()`
fires an async initial callback that does exactly that — the reduced-motion
path must redraw from inside `resize()` itself, not just once up front, or
that async clear leaves the canvas permanently blank. See `design.md`'s
homepage page rule for the full exception this carves out of the no-gradients/
no-decorative-illustration rule (scoped to `/` only).

A new conversation's title is chosen by the local model, not the literal
first message: after the first exchange, `api/llm.py`'s `generate_title`
asks the same chat model for a short title from the opening exchange, and
`/chat`/`/chat/stream` include it in the response (`ChatReply.title`) so
`ChatClient.tsx` can apply it to the session list immediately rather than
waiting on a background refresh. `db.py`'s original behavior — truncating
the first user message to 40 chars — still runs first and stays as the
fallback if title generation fails or the local LLM is unreachable.

Web chats may optionally bind one CrewAI character before their first message.
Character profiles, tool permissions, and reviewable memory/lore notes live in
SQLite (`characters`, `character_notes`, and `chat_sessions.character_id`,
migration 10). Character turns lazily load base CrewAI and run exactly one
non-delegating sequential Agent/Task/Crew through `api/character_runtime.py`'s
local Ollama adapter. Jinx—not CrewAI—owns tool routing/execution, persistence,
and SSE; CrewAI tools, memory, knowledge, embeddings, cloud providers, tracing,
and telemetry remain disabled. Evidence is collected before Crew kickoff from
the intersection of global/chat/character permissions. The visible response is
persisted before a bounded local metadata call extracts at most two durable
notes, so metadata failure cannot discard an answer. Non-character chats keep
their existing direct/LangGraph behavior. The web client sends its default
character explicitly when creating a session; the backend never applies one
implicitly, preserving compatibility with mobile clients that have no picker.

When the Chat composer has an installed image model, its optional `visuals`
mode lets the local chat model render a roleplay scene through a private
`<image_prompt>...</image_prompt>` directive. FastAPI strips that directive
from the visible reply, renders through the same local ComfyUI image pipeline,
records the PNG in the generation archive, and stores a compact attachment
reference on the assistant message. The web client shows the result inline and
reloads it from `/api/archive/{id}/file`; the attachment prompt is also fed
back into later local-Ollama turns so the visual state remains part of the
roleplay. The stream endpoint accepts the same fields additively; mobile's
existing client remains compatible and does not expose the visual toggle.

**Bug caught while wiring the archive tab**: `DELETE /api/archive/[id]`
(`src/app/api/archive/[id]/route.ts`) was missing the `requireDeviceOrLocal`
guard every sibling archive route has — it was fully unauthenticated at the
Next.js layer. Fixed to match; worth knowing in case a similar route gets
added later and the guard gets forgotten again.

**Bug caught while shipping the first release APK**: `app/index.tsx` and
`app/pairing.tsx` in jinx-mobile both redirected to the bare `/(tabs)`
route-group path instead of a concrete leaf screen (`/(tabs)/chat`) — a
group segment has no file behind it (no `app/(tabs)/index.tsx`), so
expo-router couldn't resolve it, producing "Unmatched Route" immediately on
cold launch with a stored pairing, or right after pairing completed live.
Confirmed and fixed with real on-device evidence (reproduced via logcat,
not just reasoned about), not a guess — see `mobile-qa.md`'s trap list for
the general pattern (never redirect to a bare route-group path).

**Bug caught from real-phone usage**: jinx-mobile's `app/(tabs)/chat.tsx`
had its `KeyboardAvoidingView` wrapping only the composer row, not the
message list — nothing told the list to shrink when the keyboard opened.
Android was worse: `behavior` was explicitly `undefined` there (only iOS
got `"padding"`), which is a no-op, so the keyboard just covered the input
with zero compensation. Fixed by wrapping the list + composer together
with `behavior="height"` on Android. See `mobile-qa.md`'s trap list for the
general pattern.

**What's deferred, not forgotten**: converting image generation to
job-based-with-live-progress (relaying ComfyUI's native
`ws://.../ws?clientId=` progress events) is fully designed in
`MOBILE_APP_SPEC.md` but intentionally not implemented yet — it's a
breaking change to the existing web `/image` endpoint and
`GenerationProvider.tsx`'s flow, done as a deliberate follow-up rather than
risking it in the same pass as everything else. If you're asked to add it,
the spec already has the exact endpoint shapes worked out — don't re-derive
them from scratch.

**Side effects of this work worth knowing about**: `src/app/api/video/result/[jobId]/route.ts`
and `src/app/api/archive/[id]/file/route.ts` now forward the `Range` header
and the real upstream status (200/206/416) instead of hardcoding 200 — this
was a pre-existing proxy bug (FastAPI's `FileResponse` already supported
Range; the Next.js layer just wasn't passing it through) that silently broke
video seeking/scrubbing in the *existing web app* too, not just mobile.

**Tooling for mobile work in this repo**: a `mobile-qa` subagent
(`.claude/agents/mobile-qa.md`) encodes on-device Android verification
knowledge that's expensive to re-derive — a 16KB-page AVD system image trap
that segfaults Expo Go, a stale-Metro-LAN-IP trap fixed via
`adb reverse tcp:8081 tcp:8081` + `exp://127.0.0.1:8081`, and how to tell
Expo Go's own false-crash OTA-checker race apart from a real native crash in
logcat. Reach for it instead of rediscovering these by trial and error. A
`PostToolUse` hook (`.claude/settings.json` + `.claude/hooks/mobile-typecheck.js`)
also runs `npx tsc --noEmit` in jinx-mobile automatically and **blocks**
after any edit to a jinx-mobile file — this is enforced, not just a
convention to remember.

## Design system

This project is not managed by Hallmark and must not use Hallmark instructions,
`.hallmark` state, or a Coral theme. `design.md`, `components.json`, and
`src/app/globals.css` are the current UI contract. The interface is built on
shadcn/ui (`radix-nova` style, neutral base color, lucide-react icons) —
every interactive primitive lives in `src/components/ui/*`; don't hand-roll a
new button/dialog/menu/etc. when a shadcn component already covers it.

The interface follows a neutral, content-first local-workspace direction. Use
white/grey surfaces in light mode, charcoal surfaces in dark mode — shadcn's
neutral OKLCH tokens throughout, no blue-grey accent. Do not add gradients,
texture, colored full-bleed backgrounds, decorative offset shadows, oversized
marketing headers inside workbenches, or page-specific CSS override stacks.

The interaction rules are informed by OpenAI's public Apps SDK UI guidance:
choose the lightest surface that supports the task, keep primary actions clear,
make rich media expandable, preserve edits, and expose accessible loading,
error, and selection states. This is a set of interaction principles, not an
OpenAI brand or layout clone.

The shell also draws interaction inspiration from the current
[Open WebUI](https://github.com/open-webui/open-webui) frontend: a compact
workspace rail, a quiet route bar, a joined composer, and viewport-aware model
menus. It is a reference implementation only. Do not import its Svelte app or
backend; Jinx stays a Next.js presentation wrapper over the local Ollama,
ComfyUI, SQLite, archive, and pairing logic already in this repository.

`src/app/globals.css` owns shadcn's semantic tokens (`--background`,
`--foreground`, `--card`, `--primary`, `--muted`, `--border`, `--ring`, etc.,
light in `:root` / dark in `:root[data-theme="dark"]`) plus a small set of
bespoke layout classes with no shadcn equivalent (`.chat-workspace`,
`.chat-panel`, `.chat-composer*`, `.chat-markdown`, `.app-shell`/`.app-frame`/
etc.). Keep it compact — retarget new rules onto these tokens rather than
introducing another one-off color. Existing API, chat/session, generation,
archive, model-management, pairing, and local-only behavior are business
logic and must remain unchanged during visual work.

The shared shell keeps a compact desktop rail, a small fixed header, and the
scrolling main region; the previous global footer is intentionally omitted so
chat keeps its working height. Dark mode is driven by a `data-theme` attribute
on `<html>` (not shadcn's usual `next-themes` + `.dark` class convention —
see `globals.css`'s `@custom-variant dark` line). `ThemeToggle.tsx` persists
`data-theme` before first paint using the inline script in `layout.tsx`;
retain `suppressHydrationWarning` when changing that flow. Motion is limited
to short opacity/position transitions and must respect
`prefers-reduced-motion`.

Visual QA should use the cached Playwright/Chromium setup described below. Scope
interactive selectors tightly and check keyboard focus, loading, empty, error,
and dark-mode states in addition to the default screenshot.

## Running locally

One-command Docker install (recommended — needs Docker + an NVIDIA GPU with
the NVIDIA Container Toolkit, see `README.md`):

```bash
./scripts/install.sh
```

Or without Docker, for active development — `./scripts/dev.sh` starts
Ollama, ComfyUI, the FastAPI backend (`api/`, its own `api/.venv`), and
`next dev` together, one Ctrl+C stops all four:

```bash
npm install
cp .env.local.example .env.local   # fill in API_SHARED_SECRET
python3.12 -m venv api/.venv && api/.venv/bin/pip install -r api/requirements.txt
./scripts/dev.sh
```

## Deploy topology

Self-hosted only, by design — this is a "run it on your own computer"
product, not a hosted multi-tenant service. `compose.yaml` bundles all four
services (`web`, `api`, `ollama`, `comfyui`) for exactly that: one machine,
one GPU, one user. There's no Vercel/cloud-backend split anymore.

## Version control workflow

Git is part of the implementation workflow, not an afterthought. Preserve
existing user work and keep each task recoverable:

1. **Inspect before editing.** Run `git status --short --branch`,
   `git log -1 --oneline --decorate`, and `git diff --stat`. Treat any existing
   modifications or untracked files as user-owned. Never reset, clean, discard,
   or silently fold them into a new task.
2. **Branch clean work.** When the tree is clean and the task is authorized,
   branch from the current base with the `codex/` prefix, for example
   `git switch -c codex/chat-model-picker`. Do not work directly on `master`.
   If the tree is already dirty, keep the current work intact and ask before
   rebasing, stashing, or creating a branch that would include it.
3. **Make cohesive checkpoints.** Keep a change focused and commit logical
   slices separately when a task has independent backend, frontend, or docs
   work. Stage explicit paths (avoid `git add -A` while tooling files are
   untracked), inspect `git diff --staged`, then use an imperative message such
   as `feat: add per-chat model selection` or `fix: align model picker focus`.
4. **Verify before committing.** Run the smallest relevant checks plus
   `git diff --check`. For web changes this normally includes `npx tsc --noEmit`,
   `npx eslint src`, and `npm run build`; for API changes also run the relevant
   Python checks or tests. Do not claim a commit is ready while required checks
   are failing.
5. **Report the checkpoint.** After a successful commit, confirm the commit
   hash, branch, test results, and `git status --short --branch`. Leave the tree
   clean unless the user explicitly wants work left uncommitted.
6. **Push only with approval.** Never push, open a pull request, rewrite
   history, force-push, or merge into `master` unless the user explicitly asks.
   Before pushing, re-check the remote, branch, outgoing commits, and clean
   status; use `git push -u origin <branch>` for a new feature branch.

Destructive commands such as `git reset --hard`, `git checkout --`,
`git restore`, `git clean`, force-push, and deleting branches require explicit
user authorization and a verified target. Prefer recoverable diffs, focused
commits, and a temporary branch over destructive cleanup.

## Known follow-ups, not done yet

- `npm audit` flags vulnerabilities, mostly transitive eslint-toolchain deps
  (ReDoS-class, dev-only) plus `next`→`sharp`/`postcss`. Run `npm audit fix`
  and re-check periodically.
- The original `POST /chat` is still request/response, not token-streamed —
  that's unchanged and stays that way. A streaming sibling now exists
  alongside it: `POST /chat/stream` (SSE, `api/llm.py`'s `stream_local`),
  additive and used by mobile (and by mobile-on-web as a non-streaming
  fallback via the original `/chat`).
- Images return as base64 JSON, not a file URL — fine for a single local
  user, would need rethinking for any multi-user/networked deployment.
  `MOBILE_APP_SPEC.md` also designs converting `/image` to job-based (like
  `/video`) so both support live ComfyUI-relayed progress — this one IS a
  breaking change to the existing web flow, not yet implemented.
- No message-list virtualization — fine until conversations get very long
  (the Web Interface Guidelines flag `>50 items` as the threshold to revisit).
- `docker/comfyui.Dockerfile`'s base image/CUDA version and
  `scripts/install.sh`'s GPU preflight image are pinned to specific tags that
  may drift out of date — check them against your driver's CUDA version if
  the build or preflight fails.
## Prompt intake

For substantive tasks, read and follow `agent_docs/prompt_intake.md` before
planning or editing. Keep the intake concise; ask only material questions that
cannot be answered from the repository or provided references.
<!-- codex-workflow-project-local-instructions-end -->

## Agent skills

### Issue tracker

Issues and specs for this repo live as GitHub issues; use the `gh` CLI. See `docs/agents/issue-tracker.md`.

### Triage labels

Use `needs-triage`, `needs-info`, `ready-for-agent`, `ready-for-human`, and `wontfix`. See `docs/agents/triage-labels.md`.

### Domain docs

This is a single-context repo using root `CONTEXT.md` and `docs/adr/`. See `docs/agents/domain.md`.
