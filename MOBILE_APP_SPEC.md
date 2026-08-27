# Jinx mobile companion

This is the architecture and protocol contract for the sibling
`jinx-mobile` Expo/React Native repository. The phone is a thin remote
controller: it performs no inference and never receives Jinx's internal
server secret.

## Status

Implemented and manually verified on Android:

- QR pairing, secure token storage, validation, and revocation
- SSE chat streaming and multi-session chat management
- Image and video generation through durable jobs
- Installed-model and compatible-LoRA selection
- Generation archive browsing, playback, download, and deletion
- Read-only system health
- Read-only settings mirror, theme override, and “forget this device”
- Release APK installation against the local Jinx stack

The self-hosted backend/web image route is now job-based and cancellable.
Mobile consumes the job status/result routes. Fine-grained native ComfyUI
WebSocket step relay remains optional future work; polling is the supported
public transport.

Desktop-edition pairing is deferred until the managed Windows runtime is
stable. The current self-hosted edition remains the mobile host.

## Scope

- React Native with Expo and TypeScript
- One phone paired to one user-owned Jinx host at a time
- LAN, Tailscale, or another user-configured route to the Next.js server
- No cloud relay, account system, hosted inference, or push-notification
  service
- No runtime restart/control actions from the phone
- Administrative model installation, character editing, MCP configuration,
  and device management remain on the PC

## Trust model

`API_SHARED_SECRET` proves Next.js-to-FastAPI requests and remains on the
host. Mobile uses a separate per-device credential:

1. PC Settings calls `POST /api/pairing/start`.
2. FastAPI creates a six-character code with a five-minute expiry.
3. The PC renders a QR payload containing the reachable host and code.
4. Mobile calls `POST /api/pairing/complete` with the code and device name.
5. FastAPI returns a random 32-byte token once and stores only its SHA-256
   hash.
6. Mobile stores the token in Expo SecureStore and sends
   `X-Device-Token` on every request.
7. The PC can revoke the device; validation rejects revoked or unknown tokens.

Next.js uses `requireDeviceOrLocal` on routes shared with the local browser.
`/api/system/health` uses the stricter device requirement because it has no
legacy tokenless browser caller. New mobile-visible routes must choose and test
the correct guard explicitly.

Tokens never go into AsyncStorage, logs, QR payloads, query strings, or media
URLs. Authenticated media requests send the header.

## Protocol

### Chat

- Session list/create/detail/update/delete routes mirror the web session API.
- `POST /api/chat/stream` returns SSE events for tokens, completion,
  attachments, title changes, and errors.
- Mobile uses `expo/fetch` for native streaming; the React Native built-in
  fetch cannot be assumed to provide a readable response stream.
- Web builds of the mobile client fall back to the non-streaming chat route.

A dropped stream cannot be resumed mid-generation. Keep the partial reply
visible, refresh persisted history, and let the user decide whether to retry.

### Image and video

- `POST /api/image`, `POST /api/video`, and `POST /api/video/chain`
  return `job_id`.
- Mobile polls the matching status route and fetches the result only after
  `done`.
- Status values are `queued`, `running`, `done`, `error`,
  `cancelled`, or `interrupted`.
- Image progress/status text is real job state. Video may be indeterminate when
  the provider does not expose finer progress.
- Result and archive media requests preserve `Range` and upstream
  `200/206/416` behavior for video seeking.
- Active job ids are persisted as non-sensitive state so reopening the app can
  resume polling.

The backend has a generic cancellation route. A mobile cancel control may be
added when its UX and retry behavior are designed; absence of a control is a
client scope choice, not a missing backend capability.

### Archive

Mobile reuses the authenticated archive list, file, and delete routes. Deletion
must carry the device guard just like list and file access.

### System health

Health is read-only: GPU utilization, VRAM, temperature, model-library state,
and service reachability. The mobile client may refresh while focused but does
not expose restart, unload, or container-control actions.

### Settings

Mobile mirrors non-secret assistant/default information and owns only
device-local preferences such as theme. It does not render the Hugging Face
token, edit PC settings, manage other devices, or install models.

If the client only needs to know whether a gated-model token exists, add a
boolean server field rather than returning or masking the secret.

## UX contract

### Pairing

Use the camera scanner, name the host being paired, explain where to find the
PC pairing action, and show expired/invalid codes inline. Successful pairing
navigates to the concrete `/(tabs)/chat` route.

Never redirect to a bare Expo Router group such as `/(tabs)` unless that
group has an index route.

### Chat

- Session title and active model remain visible.
- Messages grow in place during streaming.
- The composer is disabled while one turn is running.
- The selected character and visual attachments remain understandable without
  reproducing the PC's full management UI.
- The keyboard-avoidance container wraps both list and composer; Android uses
  height behavior so the input is not covered.

### Studio

- Image/Video is a clear segmented choice.
- Only installed, capability-compatible models are selectable.
- Image LoRAs are filtered by the selected model family.
- Prompt limits mirror the backend.
- Progress and error copy come from the job.
- Finished images and videos remain authenticated media views.

### Archive and health

Use expandable media, working video scrubbing, explicit destructive
confirmation, text-backed health status, and pull-to-refresh.

## Visual system

Mobile uses the same semantic token names as `src/app/globals.css`, with
values converted and defined in `jinx-mobile/src/theme.ts`. That file is the
mobile color source of truth; regenerate values from the web OKLCH tokens
rather than maintaining a second hand-tuned palette.

- Geist Sans for interface text
- Geist Mono for compact technical labels
- Inter only where the web Chat reply typography uses it
- 44px minimum targets
- 12px cards, 8px inputs, pill radius only for pill controls
- short opacity/position motion with reduced-motion support
- destructive color for errors/destructive actions, never as decorative fill
- explicit text in addition to status color

Do not use the retired Coral palette.

## Resilience

- Network transitions keep partial chat visible and refresh persisted history.
- Job polling resumes from stored ids after app restart.
- Background completion is surfaced on return; true remote push would require a
  cloud relay and is outside the local-only scope.
- Pairing expiry, token revocation, provider downtime, job interruption, and
  missing media each have distinct user-facing states.
- Never claim that an interrupted model inference can resume from the last
  token or diffusion step.

## Verification

Before declaring a mobile change complete:

1. Run TypeScript and Expo validation in `jinx-mobile`.
2. Verify the affected route through the paired host.
3. For keyboard, routing, media, networking, or native-module changes, use the
   configured `mobile-qa` agent and inspect device logs.
4. Confirm dark/light themes, reduced motion, loading, empty, error, revoked,
   and offline states where relevant.

Known device-test traps are maintained in `.claude/agents/mobile-qa.md` and
the corresponding Codex agent configuration.

## Cross-repository files

Host:

- `src/lib/device-auth.ts`
- `src/app/api/pairing/**`
- `src/app/api/devices/**`
- `src/app/api/chat/stream/route.ts`
- `src/app/api/{image,video,archive,system}/**`
- `api/main.py`, `api/db.py`, `api/system_health.py`

Mobile:

- `src/api.ts`
- `src/pairing.tsx`
- `src/theme.ts`
- `app/pairing.tsx`
- `app/(tabs)/**`
