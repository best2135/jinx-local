# Desktop private-beta release assembly

This directory is the bounded plan and metadata for assembling a shareable
Windows 11 NVIDIA private-beta candidate. The workflow is intentionally
manual or branch-validation-only and preparatory: it downloads immutable successful workflow artifacts,
validates their bytes and sidecars, creates fresh signed runtime/catalog
envelopes with protected keys, rebuilds the current-user NSIS installer with
production trust pins, and uploads a release-candidate artifact. Before any
catalog signing, it extracts and launches the exact staged Ollama runtime in a
fresh isolated model store, pulls the designated `qwen3.5:9b` starter, and
audits `/api/tags`, `/api/show`, and the official registry manifest. The
checked-in provider identity, every layer, and the exact model size must match
that live audit; only the resulting audited catalog payload is eligible for
signing.

It does not create a GitHub Release, create or push a tag, publish a release
asset, or apply Authenticode signing. The installer is unsigned by design, but
the embedded runtime and catalog trust pins are production-shaped and are
bound to the signed envelopes generated in the same CI run.

## Verified source milestones

The default dispatch inputs are bound to these successful, immutable runs:

| Source | Run | Artifact |
| --- | ---: | --- |
| Windows backend bundle | `33466954264` | `jinx-backend-bundle-33466954264` |
| Ollama `0.33.2` runtime | `33486918418` | `jinx-ollama-runtime-33486918418` |
| Unsigned Tauri installer baseline | `33466954176` | `jinx-desktop-unsigned-33466954176` |

The run IDs are workflow inputs so a later verified source can be selected;
the job accepts only numeric IDs, exact publisher artifact names, the locked
backend/Ollama filenames, and the selected installer version.

## Running the assembly

Dispatch `.github/workflows/desktop-private-beta-release.yml` from the
intended source revision. Supply the app/API/runtime/catalog versions, a tag
matching `desktop-beta-v<app-version>`, and successful backend/Ollama/installer
run IDs. The protected `desktop-private-beta-release` environment must provide
these secrets:

- `JINX_UPDATE_PUBLIC_KEY`, `JINX_UPDATE_KEY_ID`;
- `JINX_RUNTIME_MANIFEST_PRIVATE_KEY`, `JINX_RUNTIME_MANIFEST_PUBLIC_KEY`,
  `JINX_RUNTIME_MANIFEST_KEY_ID`;
- `JINX_MODEL_CATALOG_PRIVATE_KEY`, `JINX_MODEL_CATALOG_PUBLIC_KEY`,
  `JINX_MODEL_CATALOG_KEY_ID`.

Private keys exist only in the signing step's temporary directory and are
removed before that step exits. Their values are never written to the
candidate or emitted to logs. Public keys and key IDs are checked by the
bootstrap preflight and are embedded into the Tauri shell through the same
production build environment used by the signed desktop gate.

Before this workflow is available from the repository's default branch, a
push to `codex/desktop-client-boundary` that changes
`validation-request.json` runs the same expensive validation path automatically.
Workflow-only maintenance does not rerun the multi-gigabyte assembly.
That branch-only path reads the concrete values from
`validation-request.json`; it never reads `workflow_dispatch` inputs. The
request records its expected event, branch, and workflow path, and the first
step rejects any missing, extra, or mismatched field. Manual dispatch remains
the operator-controlled path and uses only its supplied inputs.

Both paths only upload a release-candidate artifact. Neither path creates a
release, pushes a tag, publishes assets, or changes repository state.

## First-chat validation handoff

The Windows first-chat smoke remains protected and operator-gated when started
through `workflow_dispatch`; its existing inputs are the staged candidate root
and the two trusted public-key paths, and it retains the self-hosted
`[self-hosted, windows, x64, nvidia]` runner with the `desktop-private-beta`
environment. Before the workflow is available from the default branch, a push
to `codex/desktop-client-boundary` can run the same full smoke on
`windows-2025` under the protected `desktop-private-beta-release` environment
after a candidate exists. The push resolver reads the production runtime and
catalog public-key secrets from that environment, writes temporary PEM files
under the exact per-run candidate root without logging their contents, and
removes that root after evidence upload. The push trigger remains path-filtered
to only `desktop-private-beta-release/first-chat-validation-request.json`.

The checked-in push request is strict: it binds the expected event, branch, and
workflow, and its exact inputs include `candidate_run_id`,
`candidate_artifact`, `hosted_runner`, `validation_revision`, `app_version`,
`api_version`, `runtime_version`, and `catalog_version`. The hosted runner is fixed to
`windows-2025`, whose Windows build satisfies the candidate's Windows 11-era
minimum. The request does not carry operator key paths. The candidate artifact name must be
`jinx-desktop-private-beta-release-candidate-<app-version>-<candidate-run-id>`;
the workflow downloads that exact name from that exact run with read-only
artifact permission, checks all requested versions in the signed metadata, and
then invokes the existing first-chat smoke. The request path never creates a
release, publishes an asset, or changes repository state.

## Persistent asset URLs

The candidate's `asset-index.json` derives every URL from the repository and
future release tag:

`https://github.com/<owner>/<repo>/releases/download/<release-tag>/<asset-name>`

The URL is metadata until a human creates the intended private GitHub Release
and uploads every exact file from `assets/` under the exact names in
`asset-index.json`. This workflow does not perform that publication step. The
runtime envelope's backend/Ollama URLs, license/notice/SBOM evidence URLs, and
the Tauri runtime/catalog bootstrap pins all use this same persistent base.

## Candidate contents and scope

The uploaded `jinx-desktop-private-beta-release-candidate-*` artifact contains:

- `assets/`: the rebuilt unsigned NSIS installer, locked backend and Ollama
  archives, their verified sidecars, and the signed runtime/catalog envelopes;
- `asset-index.json`: exact names, byte sizes, SHA-256 digests, and future
  release asset URLs;
- `evidence/`: source run bindings, the live Ollama catalog audit and its
  audited catalog payload, generated payloads, signature/bootstrap preflight
  output, installer checks, and candidate verification metadata;
- `metadata/`: this release plan and the checked-in catalog source template.

This beta is chat-only. ComfyUI is explicitly deferred, so image and video
capabilities remain unavailable and no ComfyUI bytes are accepted. The model
catalog contains metadata only: SDXL remains terms-required and the sole
starter key is `qwen3.5:9b`, an external provider-owned Ollama model; neither
model is bundled. The release plan, this catalog source, and the first-chat
smoke all bind that same key. Its provider identity is pinned to manifest
`6488c96fa5faab64bb65cbd30d4289e20e6130ef535a93ef9a49f42eda893ea7`, with
provider size and layer metadata captured in `catalog.json`.

The release workflow rechecks those values against the exact pulled runtime
and refuses to sign if the provider, manifest, size, or any layer differs. The
catalog source remains a template; `evidence/catalog-audited.json` is the
generated payload that feeds the signing step, while
`evidence/ollama-catalog-audit.json` records the local and registry evidence.

The candidate still needs human review of model terms and Ollama's broader
redistribution/compliance posture. Windows Authenticode signing, a complete
ComfyUI runtime, and actual release publication are intentionally outside this
bounded assembly workflow.
