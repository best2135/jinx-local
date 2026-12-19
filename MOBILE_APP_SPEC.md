# Mobile Companion App — Architecture & Protocol Spec

Planning document for a future, separate mobile app (iOS + Android) that acts as a
thin remote controller for this PC's local AI stack. No inference runs on the
phone — all computation stays on the host, exactly as jinx-web itself does. This
document also enumerates the concrete changes needed **in this repo** (`api/` and
`src/`) to support that mobile client; the mobile app itself will live in its own
repo and is out of scope for `AGENTS.md`/`design.md`, but the backend/frontend
changes below are not.

## Scope decisions (already made, do not relitigate without discussion)

1. **Backend gaps get designed now, not deferred.** Real-time chat streaming,
   per-step generation progress, and GPU/VRAM/temp telemetry don't exist today —
   this spec adds them as real endpoints rather than punting to a "v2."
2. **Mobile talks through the existing Next.js proxy (`src/app/api/**`), not
   directly to FastAPI.** Only `web` (port 3000) is reachable from another device
   today; `api` stays Docker-internal. A new per-device pairing/token layer is
   added in front of the Next.js route handlers, since there's no user-login
   system to hang per-device auth off of otherwise.
3. **System Health is read-only.** GPU/VRAM/temp telemetry and container status
   are visible from the phone; no restart/stop/control actions exist anywhere in
   this spec. The new `/system/health` endpoint is GET-only by construction.

## Why these constraints exist (ground truth from the current codebase)

- **Auth today is a single static secret** (`API_SHARED_SECRET`, checked by plain
  string equality in `api/main.py`'s `_require_internal_secret`). It exists only
  to prove "this request came from our own Next.js server" — it was never
  designed to be embedded in a distributed client, and there's no user
  identity system at all (`LOCAL_USER_ID = "local"` is a hardcoded constant in
  `src/lib/current-user.ts`, trusted without verification).
- **Only `web:3000` is network-reachable from another device.** Per
  `compose.yaml`: `api` uses `expose` (Docker-internal only), `comfyui` binds to
  `127.0.0.1` only, `ollama` publishes no ports at all. `web` is the only
  service bound to all host interfaces.
- **No streaming, no WebSocket, no progress percentage exist anywhere in
  `api/`.** Chat sends `"stream": False` to Ollama and blocks for the full
  reply. Video status is coarse (`queued|running|done|error`, no step count).
  Image generation is a single synchronous POST that blocks up to 120s.
- **ComfyUI itself already supports step-level progress** via its native
  `ws://.../ws?clientId=...` connection — the backend just doesn't use it yet
  (it polls `/history/{prompt_id}` over plain REST instead).
- **No GPU telemetry endpoint exists.** Nothing in `api/` shells out to
  `nvidia-smi` or reads Docker container health today.

## Step 1 — Mobile Architecture & Protocol Spec

### Framework: React Native + Expo

Not Flutter, not native Swift/Kotlin. Reasoning:

- **Streaming quality**: RN's `fetch` supports streamed response bodies for SSE;
  native `WebSocket` is a first-class RN global. Both patterns below are
  well-supported without exotic tooling.
- **Background task support**: `expo-task-manager` + `expo-background-fetch`
  (iOS BGTaskScheduler / Android WorkManager under the hood) give a real
  equivalent to what `GenerationProvider.tsx`'s naive `setInterval` can't do
  once the app is backgrounded.
- **Dev velocity over native performance**: this is a personal app for one
  user's own PC, not an App-Store-scale product. One codebase, and the
  TypeScript contracts already defined in `src/lib/api.ts` port to the mobile
  client almost verbatim. Flutter would mean a second design-token system in
  Dart for no real benefit; two native codebases would double maintenance for
  a single-developer side project.
- Ship via Expo managed workflow + EAS Build for direct device installs — no
  App Store submission required (sideload / TestFlight-internal / direct APK).

### New / modified backend endpoints

**(a) Chat streaming — SSE, not WebSocket.**
Chat is strictly server→client token push (the user's next message is always a
new POST), so SSE is the right fit — plain HTTP, trivial through Next.js route
handlers, no socket lifecycle to manage on mobile. WebSocket is reserved for (b).

- `POST /chat/stream` (FastAPI, new) — same body as today's `ChatRequest
  {user_id, session_id, message}`. Response: `text/event-stream`, one `data:
  {"token": "..."}` line per Ollama chunk (flip `api/llm.py`'s `"stream": False`
  → `True`, iterate the response instead of one blocking read), closed by
  `data: {"done": true, "reply": "<full text>"}`. Mid-stream failure: `data:
  {"error": "<message>"}` then close.
- `POST /api/chat/stream` (Next.js, new) — pass-through:
  `new Response(upstream.body, {headers: {"Content-Type": "text/event-stream",
  "Cache-Control": "no-cache", "Connection": "keep-alive"}})`, the same raw-body
  passthrough pattern `fetchVideoResult`/`fetchArchiveFile` already use.
- **`POST /chat` (existing, non-streaming) stays unchanged** — this is additive
  for mobile, not a replacement for the web app's current chat flow.

**(b) Generation progress — internal ComfyUI websocket relay; image becomes job-based.**
A mobile client can't reliably hold a 120s blocking HTTP request across a
cellular↔Tailscale transition, so image generation moves to the same
job+poll pattern video already uses. This unifies both paths onto one
progress mechanism instead of maintaining two.

- FastAPI opens `ws://{COMFYUI_URL}/ws?clientId={job_id}` internally when a job
  starts (reusing `job_id` as ComfyUI's `client_id`, replacing the current
  hardcoded `"jinxweb-video"` constant in `video_models.py`), listens for
  `executing`/`progress` messages, and writes them into the job dict.
- `POST /image` (**breaking change**) → now returns `{job_id}` immediately,
  matching `/video`'s shape. The synchronous inline-base64 response is
  removed.
- `GET /image/status/{job_id}` (new) → `{status, error, progress: {step,
  total_steps} | null}`.
- `GET /image/result/{job_id}` (new) → `FileResponse` (image/png), 409 if not
  done — mirrors `/video/result` instead of inventing a third response shape.
- `GET /video/status/{job_id}` (modified) → add `progress: {step,
  total_steps} | null` alongside the existing `status`/`error`.
- Matching Next.js routes: `POST /api/image` now returns `{job_id}`; add
  `GET /api/image/status/[jobId]` and `GET /api/image/result/[jobId]`,
  mirroring the existing video routes.
- **Fix the Range-header proxy bug now**, since mobile video/image playback
  needs it: `src/app/api/video/result/[jobId]/route.ts`,
  `src/app/api/archive/[id]/file/route.ts`, and the new `image/result` route
  must forward the incoming `Range` header to the upstream fetch and pass
  through the real upstream status (200/206/416) instead of hardcoding 200.
  FastAPI's `FileResponse` already supports Range correctly — this is purely a
  proxy-layer fix, and it also fixes video seeking in the *existing* web app,
  which is very likely also broken today for the same reason.

**(c) GPU/VRAM/temp telemetry — new read-only `/system/health`.**

```json
GET /system/health →
{
  "gpu": [{"index": 0, "name": "...", "utilization_pct": 42,
            "vram_used_mb": 8192, "vram_total_mb": 24576, "temp_c": 61}],
  "containers": [{"name": "ollama", "status": "healthy"},
                 {"name": "comfyui", "status": "healthy"},
                 {"name": "api", "status": "healthy"},
                 {"name": "web", "status": "healthy"}]
}
```

GPU data via `nvidia-smi --query-gpu=index,name,utilization.gpu,memory.used,
memory.total,temperature.gpu --format=csv,noheader,nounits`, parsed into the
shape above. Container status via each service's own existing health surface
(`ollama list`, ComfyUI's `/system_stats` — both already used as the compose
healthchecks) rather than mounting a Docker socket into `api`, which would
expand privileges beyond what read-only telemetry needs. `GET /api/system/health`
in Next.js is a straight pass-through, gated by the same device-token check as
every other mobile route. No POST/restart route exists anywhere in this design.

**(d) Device pairing / auth.**

New tables in `api/db.py`:

```sql
CREATE TABLE IF NOT EXISTS devices (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  token_hash TEXT NOT NULL,
  created_at TEXT NOT NULL,
  last_seen_at TEXT NOT NULL,
  revoked_at TEXT
);
CREATE TABLE IF NOT EXISTS pairing_codes (
  code TEXT PRIMARY KEY,
  created_at TEXT NOT NULL,
  expires_at TEXT NOT NULL,
  consumed INTEGER NOT NULL DEFAULT 0
);
```

Handshake:

1. Web Settings page gets a new "Paired Devices" section. `POST
   /api/pairing/start` → FastAPI `POST /pairing/start` inserts a 6-char,
   5-minute-expiry `pairing_codes` row, returns `{code, expires_at}`. Next.js
   renders a QR code (client-side, e.g. `qrcode.react`) encoding `{"host":
   "<the URL the owner is currently reaching web through>", "code": "<code>"}`
   — `host` is read from the request itself (`request.headers.get("host")`),
   so it's correct whether that's a LAN IP or a Tailscale MagicDNS name.
2. Phone scans the code, `POST {host}/api/pairing/complete {code,
   device_name}`.
3. FastAPI `POST /pairing/complete` validates the code, marks it consumed,
   generates a 32-byte random token, stores only `sha256(token)` in
   `devices.token_hash`, and returns `{device_id, token}` **once** — the raw
   token is never stored or retrievable again after this response.
4. Phone stores `token` in Expo `SecureStore` (Keychain/Keystore-backed),
   never in `AsyncStorage`.
5. Every mobile request sends `X-Device-Token: <token>`. A new Next.js guard
   validates it via FastAPI `POST /devices/validate {token}` (itself behind the
   existing `X-Internal-Secret`), which checks the hash, confirms
   `revoked_at IS NULL`, updates `last_seen_at`. Next.js caches a valid result
   for ~30s to avoid round-tripping on every request. Invalid → 401 before any
   business endpoint runs.
6. **Device management stays in the web Settings page**, not mobile-only: list
   `{name, last_seen_at}` per device with a Revoke button (`DELETE
   /api/devices/[id]` → `DELETE /devices/{id}` sets `revoked_at`).
7. The existing `X-Internal-Secret` contract between Next.js and FastAPI is
   untouched — the device token is a new layer strictly between phone and
   Next.js.

### Reconnection / resilience

- **Chat SSE**: connection stays open only while the chat screen is
  foregrounded. On a network transition (Wi-Fi↔Tailscale, detected via
  `@react-native-community/netinfo`) or stream error, the last partial message
  stays visible at 60% opacity with a small "Reconnecting…" label — no
  spinner, consistent with the app's "no celebratory motion" stance. Because
  Ollama's stream can't be resumed mid-generation and the backend only
  persists a reply once it's complete, a dropped connection is surfaced
  honestly ("message may not have completed — check chat history") with a
  manual refresh rather than a fake resume.
- **Job polling** (image/video): foreground behavior matches
  `GenerationProvider.tsx`'s existing interval pattern. Backgrounded:
  registered via `expo-background-fetch` (soft ~15min OS-enforced minimum on
  iOS) with a local notification fired on next foreground resume if the job
  finished meanwhile. True push notification delivery would need a relay
  service reachable from the PC to Apple/Google's push gateways — out of scope
  for a zero-cloud-dependency app, called out here as a known gap rather than
  designed around.
- **State survives app kill**: job IDs and active `session_id` persist to
  `expo-sqlite`/`AsyncStorage` (non-sensitive only, never the device token) so
  a killed-and-reopened app resumes polling instead of losing the job —
  already an improvement over the web app's in-memory-only state today.

## Step 2 — Core UX Flows

**Pairing** — camera QR scanner, helper text pointing at Settings → Paired
Devices on the PC. Success auto-navigates to Chat. Expired/invalid code shows
inline error + outline-button retry.

**Chat** — header shows session title (auto-derived, same as web) plus a
mono-label model-name eyebrow; tapping it opens an info sheet explaining the
model is shared across all devices (surfaced explicitly, not hidden). User
bubbles right-aligned, `--radius-card` (12px, not full pill — pill radius stays
reserved for buttons). Assistant bubbles left-aligned, `muted` background,
Inter font (the one documented web one-off, ported as-is). Streaming: bubble
grows token-by-token, no cursor blink, a static "…" placeholder removed on
first token. Composer disabled mid-stream (matches the backend's single-turn
model).

**Image / Video studio** — segmented Image/Video control. Model picker: same
label/hint/installed-badge/license pattern as web's `ImageClient.tsx`, tapping
an uninstalled model routes into the download flow. Prompt: single multiline
input with a client-side 400-char counter mirroring the server cap. Generate →
job created → progress view ("Generating… step 14/30" from the new relayed
progress field) with a solid-fill (no shimmer) progress bar. **No
cancel button** — no job-cancellation endpoint exists in the backend, so this
isn't offered rather than faked. Done state renders the image or a native
video player with working scrub (once the Range fix lands). **Explicitly not
included**: steps/seed/dimensions/negative-prompt sliders — no backend
parameters exist for these today; adding them would be new product surface,
not parity, and isn't part of this spec.

**System Health** — one card per GPU (utilization %, VRAM used/total, temp,
static fill bars, no animation), a container status list (name + a monochrome
status dot inside a `muted` badge, paired with explicit "HEALTHY"/"DOWN"
text rather than color alone). No control actions anywhere. Pull-to-refresh
plus a 5s auto-refresh while the screen is focused (fast enough to feel live,
not so fast it hammers `nvidia-smi`).

## Step 3 — Component Tokens & States

The mobile client uses jinx-web's actual shadcn/ui semantic tokens — same
names, same values — not an approximate hand-rolled palette. `src/theme.ts`'s
`light`/`dark` objects are the sRGB conversion of `globals.css`'s oklch tokens
(OKLab → linear sRGB → gamma-encoded, computed directly from the oklch values,
not eyeballed). Regenerate the table below the same way if the web token
source ever drifts, rather than hand-editing component colors:

| Token | Light | Dark | Use |
|---|---|---|---|
| `background` | `#FFFFFF` | `#0A0A0A` | screen bg |
| `foreground` | `#0A0A0A` | `#FAFAFA` | text, icons |
| `card` | `#FFFFFF` | `#171717` | raised surface (rarely used directly — see `muted`) |
| `cardForeground` | `#0A0A0A` | `#FAFAFA` | text on `card` |
| `primary` | `#171717` | `#E5E5E5` | button fill, selected-state fill/border |
| `primaryForeground` | `#FAFAFA` | `#171717` | text/icons on `primary` |
| `secondary` / `muted` / `accent` | `#F5F5F5` | `#262626` | card/bubble/badge/track bg (mobile's actual second surface) |
| `secondaryForeground` / `mutedForeground` / `accentForeground` | mixed — see `theme.ts` | mixed | muted text, mono-labels |
| `destructive` | `#E7000B` | `#FF6467` | error text, delete actions, unhealthy status dot |
| `destructiveForeground` | `#FAFAFA` | `#FAFAFA` | text on a destructive fill |
| `border` / `input` | `#E5E5E5` | `#FFFFFF1A` / `#FFFFFF26` | borders (dark mode is literal alpha-over-background, not a solid gray) |
| `ring` | `#A1A1A1` | `#737373` | focus rings |
| `sidebar` / `sidebarForeground` / `sidebarBorder` | `#FAFAFA` / `#0A0A0A` / `#E5E5E5` | `#171717` / `#FAFAFA` / `#FFFFFF1A` | tab bar chrome — mobile's equivalent of web's `AppRail`, the one other place tokens diverge from plain `background`/`border` |
| `sidebarPrimary` | `#171717` | `#1447E6` | the one deliberately saturated token in the whole system (dark mode only) |

- **Spacing** (px): 3xs 4 · 2xs 8 · xs 12 · sm 16 · md 24 · lg 32 · xl 48 ·
  2xl 72 · 3xl 112.
- **Radius**: card 12 · pill 999 (buttons only) · input 8.
- **Typography**: Geist Sans (display+body, loaded via `expo-font` +
  `@expo-google-fonts/geist`), Geist Mono for eyebrows/mono-labels and chat
  code spans (11px, 0.08em tracking, uppercase, `mutedForeground`), Inter
  (`@expo-google-fonts/inter`) for chat-reply bubble text only — do not
  extend Inter anywhere else, matching the web app's explicit scoping of it.
- **Button**: compact neutral primary control — `backgroundColor: primary`, `borderRadius: 999`, ~11×20px padding, `color: primaryForeground`, 15px/600. `.btn--outline`: transparent bg, 1px `border`, `foreground` text.
- **Motion**: 120–180ms, `Easing.bezier(0.16, 1, 0.3, 1)`, opacity/scale only,
  no spring/bounce anywhere, collapse to 0ms when
  `AccessibilityInfo.isReduceMotionEnabled()` is true.
- **States**: Idle = default. Streaming = in-place token growth, no cursor
  blink. Generating = solid-fill progress bar + step count, no shimmer.
  Reconnecting = 60% opacity + static "Reconnecting…" label, no spinner.
  Error = `destructive` text + outline retry button, matching web's actual
  `text-destructive` treatment on delete/error UI (Archive, Settings) — this
  supersedes an earlier "no dedicated error hue" decision from before mobile
  had the real token available.
- **Icons**: `react-native-svg`, `viewBox 0 0 24 24`, explicit `stroke` color
  prop set to `foreground` (RN SVG doesn't inherit CSS `currentColor`),
  `fill="none"`, 1.4–1.6 stroke weight, always monochrome, circular `muted`
  badge background when used as a status/avatar marker.

## Implementation status

- **(a) Chat streaming — done.** `POST /chat/stream` (SSE) exists in
  `api/main.py` (`stream_local` in `api/llm.py`), proxied at
  `src/app/api/chat/stream/route.ts`, consumed on mobile via `expo/fetch` in
  `src/api.ts`'s `streamMessage` (falls back to the non-streaming `sendMessage`
  on `Platform.OS === "web"`, since `expo/fetch` doesn't support web). The
  existing `POST /chat` is unchanged, exactly as designed above.
- **(b) Job-based image gen + progress relay — not started.** Still exactly as
  designed below; this is the breaking-change piece (existing `/image`
  endpoint + `GenerationProvider.tsx`), deliberately not bundled with (a).
- **(c) System Health, (d) Device pairing — done**, both as designed.
- **Beyond this spec's original Step 2 UX flows**: an **Archive tab**
  (browse/view/delete past generations, reusing the already-existing
  `GET/DELETE /api/archive/**` endpoints — no backend changes) and a
  **Settings tab** (dark-mode override, read-only assistant/default-chat-model
  mirror, self-service "forget this device") were added later. Neither was
  in the original UX flow list below; both were scoped deliberately narrow
  to avoid re-litigating the device-management-stays-web-only and
  model-downloads-stay-web-only decisions made elsewhere in this doc — the mobile
  Settings tab does not let you edit assistant config or manage other
  devices, only itself. A **multi-session chat sheet** was also added —
  list/switch/create/delete conversations from a slide-up sheet off the
  Chat header, wired to session endpoints `src/api.ts` already had unused.
  The original Chat UX flow above described only a single active session's
  title in the header; this extends it to match the web app's session
  sidebar rather than replacing anything designed there.
- **First installable release APK — built and manually verified.** Not just
  Expo Go / a dev client: `expo run:android --variant release` in
  jinx-mobile now produces a real APK, installed and confirmed working
  against this machine's own Ollama/ComfyUI stack. Getting there required
  fixing an "Unmatched Route" crash (both `app/index.tsx` and
  `app/pairing.tsx` redirected to the bare `/(tabs)` group path instead of
  a concrete leaf screen — see jinx-web's `AGENTS.md` and
  `.claude/agents/mobile-qa.md` for the fix and the general trap it
  represents) and adding release-build config that a dev-client-only
  workflow never exercised: Android camera/audio permissions, a fixed
  package id, and a cleartext-HTTP config plugin (`app.json`,
  `plugins/withCleartextTraffic.js`).

## Flagged issues to resolve before/during implementation

1. **`hf_token` is returned in plaintext on every `GET /settings` today.**
   Recommendation: don't render this field in the mobile Settings mirror at
   all (omission, not masking — masking implies a security property that
   isn't there). If mobile ever needs to know gating status, add a
   `hf_token_set: boolean` field instead of exposing the raw value. Worth
   fixing server-side regardless of mobile.
2. **Range-header proxy bug** — must be fixed in three route files (see
   above) for any mobile video scrubbing to work, and likely fixes a latent
   bug in the existing web app's video player too.
3. **Image generation becoming job-based is a breaking change** to the
   existing `GenerationProvider.tsx` web flow, not purely additive — the web
   app's `generateImage()` needs to adopt the same poll pattern it already
   uses for video, and this needs testing against the web UI, not just mobile.
4. **Chat model selection is now per conversation on web.** The Settings
   value remains the default for new chats and the fallback for legacy
   sessions with no pinned model. Session create/list/detail responses add a
   model field and existing clients remain compatible because chat requests
   still resolve the model server-side. The current mobile app does not yet
   expose the selector; it will use a model pinned from web correctly, but its
   displayed Settings model is only the default until mobile reads the active
   session's model.

## Critical files for implementation

- `api/main.py`, `api/db.py`, `api/llm.py`, `api/video_models.py`,
  `api/image_models.py` — backend endpoint/schema changes.
- `src/lib/api.ts`, `src/components/GenerationProvider.tsx` — proxy layer +
  polling pattern to extend/mirror.
- `src/app/api/video/result/[jobId]/route.ts`,
  `src/app/api/archive/[id]/file/route.ts` — Range-header bug fix.
- `src/app/settings/SettingsClient.tsx` — new Paired Devices section.
- `src/app/globals.css`, `design.md` — token source of truth for the mobile
  port.
- `compose.yaml` — confirms current network topology; no changes required for
  this design (mobile stays behind `web`, `api` stays Docker-internal).
