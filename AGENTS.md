<!-- BEGIN:nextjs-agent-rules -->
# This is NOT the Next.js you know

This version has breaking changes — APIs, conventions, and file structure may all differ from your training data. Read the relevant guide in `node_modules/next/dist/docs/` before writing any code. Heed deprecation notices.
<!-- END:nextjs-agent-rules -->

# jinx-web

Next.js (16, App Router, TS, Tailwind v4) frontend + a self-contained FastAPI
backend (`api/`) wrapping multiple local AI models behind one interface:
chat, image generation, and video generation, plus an archive of past
generations and a settings page for the assistant's name/system prompt.
Fully standalone — no dependency on any sibling repo — and fully local: chat
only ever calls a local Ollama server, image/video generation only ever
calls a local ComfyUI instance. No cloud LLM/image APIs are called anywhere;
there's no config path that sends a prompt off this machine. The whole stack
(`web`, `api`, `ollama`, `comfyui`) ships as one Docker Compose bundle — see
`compose.yaml` and "Deploy topology" below.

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

**This is a Hallmark-managed project** (`.claude/skills/hallmark`, from
[Nutlope/hallmark](https://github.com/Nutlope/hallmark)). **`design.md` at the
project root is the locked source of truth** — genre, theme, typography,
spacing, motion, CTA voice, per-page allowances, and a **changelog** at the
top. Read it before changing anything visual; extend it rather than
improvising a one-off value. `.hallmark/log.json` is the project-memory
record.

**Current picks: genre `modern-minimal`, theme `Coral`** — warm-grey paper,
a single restrained coral accent used only as a *highlighter* (focus rings,
links, error text — never a fill), Geist Sans/Mono, ink-filled pill buttons,
minimal motion. This is the **second** theme for this project — read
`design.md`'s changelog before assuming otherwise. The first pass used
`playful`/`Hum` (cream paper, pear-yellow multi-accent, marquee footer,
pulsing character mark, star-burst celebrations); the user reviewed it live
and rejected it outright ("looks so bad," specifically the marquee motion and
the yellow). **None of Hum's signature moves exist in this codebase anymore**
— no character-mark pulse/wobble, no star-burst, no color-shift tinted
cards, no marquee footer, no bounce/spring easings. If you're tempted to
reach for any of those because they sound like good "anti-slop" polish, they
were tried here and explicitly rejected by this user — don't reintroduce
them without asking first.

The homepage may keep one deadpan copy aside beneath its hero as the voice
reconciliation with Jinx's actual non-hype Discord persona
(`config.SYSTEM_PROMPT`). App workbenches intentionally do not repeat
explanatory title/description/asides above their controls.

**Dark mode** has a manual toggle (`ThemeToggle.tsx`, header, persists to
`localStorage`) that overrides the `prefers-color-scheme` default — both are
wired through a `data-theme` attribute on `<html>`, set before first paint
by an inline script in `layout.tsx` (Next's documented
"preventing flash before hydration" pattern; the `<html>` tag needs
`suppressHydrationWarning` for this, don't remove it). **Dark paper is true
black** (`oklch(0% 0 0)`), a deliberate, explicit override of `color.md`'s
"never pure black" default — the user asked for "solid color like black"
after the first (properly-by-the-book, warm-tinted-near-black) attempt.
Don't "fix" this back to a tinted near-black thinking it was an oversight.

**Token system** — `src/app/globals.css`: `--color-paper` / `-2` (warm-grey
surfaces), `--color-ink` (near-black text) / `--color-ink-2` (muted, 7.5:1 vs
paper), `--color-accent` (coral, *surfaces/tints only*), `--color-accent-ink`
(coral, darkened to 5.77:1 vs paper — **use this one for any text, icon
stroke, or focus ring**; the raw `--color-accent` only clears ~3.5:1 and
fails WCAG text contrast). All wired to Tailwind via `@theme inline` —
`bg-paper`, `text-ink-2`, `text-accent-ink`, etc. Geist Sans + Geist Mono via
`next/font/google` in `layout.tsx` (first-party Vercel fonts, no external
Google Fonts `<link>` needed).

**Component system.** `.btn` is ink-filled (solid near-black, paper-colored
text) — modern-minimal's canonical "black-filled primary" pair, *not*
accent-filled; `.btn--outline` is the secondary (hairline border,
transparent). `.card` is a plain bordered surface, no color tinting — the
accent's 3%-of-viewport budget goes to focus rings and small highlights, not
backgrounds. Both defined once in `globals.css`; compose, don't duplicate.

**`<Logomark>`** (`src/components/Logomark.tsx`) is a plain single-color ink
glyph shown in a neutral `bg-paper-2` badge — no color, no animation. It's
just a wordmark icon now, not a "character mark" (that was Hum-specific).

**Nav** (`Header.tsx` + `HeaderNav.tsx`) — wordmark left, a theme toggle
right, static (no floating-pill/frost-on-scroll complexity). The center link
list has **5 destinations** (chat / image gen / video gen / archive /
settings). It's still labeled N1a in the codebase from when the app
"genuinely had 2 destinations" (chat, image) — that justification is stale
now that there are 5, so don't cite it if you're revisiting nav; re-derive
against the current routing table instead. There used to be a sign-in/out
button on the right too — removed along with Discord OAuth, not an
oversight. **Footer is Ft2** (`Footer.tsx`) — one static centered line, no
motion at all.

**`HeaderNav.tsx` is `hidden sm:flex` with no mobile fallback — this is
deliberate, not an oversight.** A mobile hamburger menu was built and
verified working in one session, then explicitly reverted at the user's
request once the **jinx-mobile** native app (see "Mobile companion app"
below) entered the picture — phone users get the dedicated app, not a
squeezed-down version of this desktop-oriented web UI. Don't re-add mobile
nav here without asking first; the underlying decision (native app handles
phones) hasn't changed.

**Layout shell** (`layout.tsx`): `body` is `h-dvh overflow-hidden flex-col`;
`Header` and `Footer` are fixed-size flex siblings, `<main>` is the
`flex-1 min-h-0 overflow-y-auto` scroll container. This means the homepage's
below-fold content scrolls *inside* `main`, not the whole document — a
full-page screenshot tool (or `Cmd+End`) won't show it unless it actually
scrolls the `main` element. Chosen because `/chat` genuinely needs this
shape (message list scrolls, input bar stays put); the marketing homepage
inherits it from the shared shell rather than getting its own layout.

Motion uses React's `<ViewTransition>` (ships with the Next 16 bundled React
canary — see `.claude/skills/react-view-transitions`, and
`experimental.viewTransition` in `next.config.ts`): a bare quiet fade wraps
`{children}` in `layout.tsx` for route changes (120–180ms, `--ease-out`, no
spring/bounce); chat messages / image results get `enter="fade-in"` (state
updates wrapped in `startTransition`, keyed by a stable per-message id, not
array index).

**Also installed**: `taste-skill` and siblings (`.claude/skills/`, from
[Leonxlnx/taste-skill](https://github.com/Leonxlnx/taste-skill) —
`minimalist-skill`, `redesign-skill`, `brutalist-skill`, `soft-skill`,
`brandkit`, etc.) — not yet used on this project, installed for future
reference. Also Vercel Labs skills (from
[vercel-labs/agent-skills](https://github.com/vercel-labs/agent-skills)):
`web-design-guidelines`, `react-best-practices`, `composition-patterns`,
`react-view-transitions`. Skills occasionally sit unresolved via the `Skill`
tool in a session that predates their installation, then self-resolve once
any file in the repo is touched (apparently triggers a project rescan) — if
a skill 404s early in a session, try again after any edit before assuming
it's broken.

**Visual QA**: no browser tool was connected in one earlier session, so
screenshot verification used `playwright-core` (driver only — the actual
Chromium binary was already cached at
`~/.cache/ms-playwright/chromium-1228/`, launched with `executablePath`
pointing directly at it, `--no-sandbox`). No pages are auth-gated anymore
(there's no login), so that session's workaround of temporary unauthenticated
`dev-preview` routes no longer applies — every page is directly
screenshotable. When driving the page programmatically, scope button
selectors tightly (`getByRole('button', {name: 'send', exact: true})`) —
still good practice even without a sign-in form to accidentally hit.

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
python3 -m venv api/.venv && api/.venv/bin/pip install -r api/requirements.txt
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
