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
(`wan22`, Wan 2.2 14B text-to-video). Ollama's chat model is a single env var
(`LOCAL_LLM_MODEL` in `api/config.py`), not a registry, since Ollama already
has its own model management.

Single-tenant, no login: `src/lib/current-user.ts` exports a fixed
`LOCAL_USER_ID` used everywhere the API needs a user id. This is meant to run
on your own computer, not as a shared multi-user service — a login screen in
front of a localhost-only app was judged pure friction, not real security.

## Architecture

```
browser → jinx-web (Next.js)
            └─ Route Handlers (app/api/chat[/sessions/[id]], app/api/image,
               app/api/video[/status/[jobId]][/result/[jobId]],
               app/api/archive[/[id]][/[id]/file], app/api/settings)
                 → proxy to the local FastAPI service, with X-Internal-Secret header
                                            ↓
                                  api/ (FastAPI, same repo, own venv/container)
                                            ├─ api/llm.py            → local Ollama only (chat)
                                            ├─ api/image_models.py,
                                            │  video_models.py       → local ComfyUI only, driven by
                                            │                          api/model_registry.py + api/models/*.json
                                            ├─ api/chat_store.py, db.py → SQLite (sessions, messages, generation records)
                                            └─ api/settings_store.py → assistant name/system prompt
```

The browser never talks to FastAPI directly — only this Next.js server does.
`API_SHARED_SECRET` (same value in `.env.local`/`.env.docker` for both
services) is what lets FastAPI trust a request actually came from here, not
directly from the internet — this is unrelated to user auth (there isn't
any) and stays even though the login screen doesn't. See `src/lib/api.ts`
and `api/main.py`.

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

The **one deadpan copy aside per page** (see the line under the homepage
hero, and equivalents on `/chat` / `/image`) survived the theme switch — it's
the voice reconciliation with Jinx's actual non-hype Discord persona
(`config.SYSTEM_PROMPT`), independent of which theme is running.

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
list now has **5 destinations** (chat / image gen / video gen / archive /
settings), added as video/archive/settings shipped — it was originally
justified as N1a specifically because the app "genuinely had 2
destinations" (chat, image); that justification no longer holds now that
there are 5, so don't cite the old 2-destination reasoning as a reason to
keep the current layout unquestioned if you're revisiting nav — re-derive
it against the routing table for a 5-destination app instead. There used to
be a sign-in/out button on the right too — removed along with Discord OAuth,
not an oversight. **Footer is Ft2** (`Footer.tsx`) — one static centered
line, no motion at all.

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

## Known follow-ups, not done yet

- `npm audit` flags vulnerabilities, mostly transitive eslint-toolchain deps
  (ReDoS-class, dev-only) plus `next`→`sharp`/`postcss`. Run `npm audit fix`
  and re-check periodically.
- Chat is request/response, not token-streamed — `api/llm.py`'s Ollama call
  is non-streaming (`stream: False`). Streaming would need that rewritten.
- Images return as base64 JSON, not a file URL — fine for a single local
  user, would need rethinking for any multi-user/networked deployment.
- No message-list virtualization — fine until conversations get very long
  (the Web Interface Guidelines flag `>50 items` as the threshold to revisit).
- `docker/comfyui.Dockerfile`'s base image/CUDA version and
  `scripts/install.sh`'s GPU preflight image are pinned to specific tags that
  may drift out of date — check them against your driver's CUDA version if
  the build or preflight fails.
