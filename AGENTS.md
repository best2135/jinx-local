# AGENTS.md

## Start here

Jinx is a single-user, local-first AI workspace. Before substantive work:

1. Inspect `git status --short --branch`, `git log -1 --oneline --decorate`,
   and `git diff --stat`. Preserve every existing change as user-owned.
2. Read the source of truth for the area being changed:

   | Area | Required document |
   |---|---|
   | System boundaries, jobs, storage, auth | `ARCHITECTURE.md` |
   | UI, interaction, accessibility | `design.md` |
   | Mobile protocol or sibling app | `MOBILE_APP_SPEC.md` |
   | Model registry, downloads, LoRAs | `api/models/README.md` |
   | Domain terminology and durable decisions | `CONTEXT.md`, `docs/adr/` |
   | Unattended Codex Goal | `docs/agents/autonomous-workflow.md` |

For a Codex Goal or an explicit request to continue substantive coding work
unattended, read `docs/agents/autonomous-workflow.md` before planning,
delegating, editing, or deciding completion.

## Next.js 16

This is not the Next.js in model training data. Before changing Next.js APIs,
conventions, or file structure, read the relevant guide under
`node_modules/next/dist/docs/` and heed its deprecations.

## Product invariants

- All inference is local. Chat uses Ollama; image and video generation use
  ComfyUI. There is no cloud inference fallback.
- Optional search, public-page reading, and MCP tools are off by default.
  Their network boundary is explicit; enabling them never moves inference to
  the cloud.
- The product is single-tenant and has no login. `LOCAL_USER_ID` is fixed.
- In the current self-hosted edition, the browser talks only to Next.js Route
  Handlers. Next.js authenticates to FastAPI with `X-Internal-Secret`.
  Mobile device tokens are a separate client-to-Next.js boundary.
- Image and video prompts are always rewritten by the pinned local prompt
  enhancer before ComfyUI receives them. Preserve model-specific enhancer
  overrides and source-model propagation for derived operations.
- Image/video model availability is registry data in
  `api/models/{image,video}.json`. Workflow types remain implemented in
  `api/image_models.py` and `api/video_models.py`; a new workflow family
  can therefore require Python changes.
- Long-running generation and download work uses the durable `jobs` table,
  the bounded runner, polling, cooperative cancellation, and explicit
  interrupted state. Do not reintroduce unbounded background threads.
- Generation results are durable artifacts in SQLite plus files under the API
  data directory. Preserve provenance, archive compatibility, and Range-aware
  media responses.
- Code workspaces are restricted to configured roots. AI may propose reviewed
  edits and copyable commands; it does not autonomously execute shell commands,
  stage Git changes, or write outside the selected workspace.

## Current and planned distributions

The current usable distribution is the self-hosted Next.js/FastAPI/Ollama/
ComfyUI stack, normally run with Docker Compose.

The accepted desktop direction is documented in `docs/adr/0001` through
`0005`: Windows 11 with NVIDIA first, Tauri with an embedded frontend, a
Jinx-managed runtime, staged runtime/model downloads, and a separate advanced
self-hosted edition. These ADRs describe accepted direction, not shipped
functionality. Do not document a desktop installer as available until it
exists and has been verified.

## UI work

Read `design.md` before changing visual or interaction behavior.

- Use shadcn/ui primitives from `src/components/ui/`; do not hand-roll a
  primitive that already exists.
- Use the neutral semantic tokens in `src/app/globals.css`. Dark mode is
  `data-theme`-based, not `next-themes`/`.dark`.
- Keep workspace pages compact and task-focused. Motion is restrained and
  respects `prefers-reduced-motion`.
- Preserve API behavior, generation state, archive storage, pairing, and user
  edits during presentation work.

## Mobile work

The sibling `jinx-mobile` repository is a thin Expo/React Native controller;
it performs no inference. Read `MOBILE_APP_SPEC.md` before changing either
side of its protocol. Use the configured `mobile-qa` agent for on-device
verification when device-less checks are insufficient. Do not redirect Expo
Router to a bare route-group path; use a concrete leaf route.

## Running and verification

Self-hosted install:

```bash
./scripts/install.sh
```

Development:

```bash
npm install
cp .env.local.example .env.local
python3.12 -m venv api/.venv
api/.venv/bin/pip install -r api/requirements-self-hosted.txt
api/.venv/bin/pip install -r api/requirements-dev.txt
./scripts/dev.sh
```

Use the smallest relevant checks, then the full area checks when warranted:

```bash
npx tsc --noEmit --pretty false
npm run lint
npm run build
npm run lint:python
npm run test:python
npm run check:python
git diff --check
```

Do not claim success while required checks are failing.

## Version control

- Work on a `codex/` branch when the tree is clean and the task authorizes
  changes. Never work directly on `master`.
- If the tree is dirty, preserve it. Do not stash, reset, restore, clean,
  rebase, or create a branch that silently includes unrelated work.
- Stage explicit paths and inspect the staged diff. Avoid `git add -A`.
- Make cohesive, imperative commits only after relevant verification passes.
- Never push, open a PR, merge, rewrite history, force-push, deploy, or release
  without explicit user authorization.
- Destructive Git operations and branch deletion require explicit approval and
  a verified target.

## Repository process

- GitHub issues are the tracker. Read `docs/agents/issue-tracker.md`.
- Triage labels are defined in `docs/agents/triage-labels.md`.
- Domain language and ADR handling are defined in `docs/agents/domain.md`.
