# Model registry contract

`image.json` and `video.json` define the generation models Jinx knows how
to drive. `api/model_registry.py` loads them once at backend startup.
`api/models_download.py` adds installed/downloadable state and performs
registry-backed downloads.

The JSON files—not this README—are the exact current catalog.

## Adding or changing a model

For a model using an existing workflow `type`:

1. Add or edit its JSON entry.
2. Provide the required filenames and loader fields for that workflow type.
3. Declare at least one valid `capabilities` value.
4. Add accurate install size, source, license, and file metadata.
5. Place the files in the matching ComfyUI model subfolders or let Jinx
   download them.
6. Restart FastAPI and verify listing, installation detection, generation,
   provenance, and failure behavior.

Adding a new workflow family also requires a graph builder in
`api/image_models.py` or `api/video_models.py`. The registry is
hot-swappable data for supported workflow types; it is not a generic ComfyUI
workflow interpreter.

`${VAR_NAME}` placeholders are substituted from caller-provided
configuration values. Keep environment defaults in `api/config.py`.

## Required concepts

### Capabilities

Every entry has a non-empty `capabilities` array using values from
`api/capabilities.py`:

- `text_to_image`
- `image_to_image`
- `upscale`
- `text_to_video`
- `image_to_video`

Chat capability is discovered from installed Ollama tags rather than stored in
these registries.

### Workflow type

`type` selects the Python workflow builder and therefore determines which
loader fields are required. Keep product capability separate from graph shape:
two models can expose the same capability through different workflow types.

### Installation

An `install` object describes:

- `size_gb`
- `license` and `license_note`
- upstream `source_url`
- the files Jinx may download, including URL, ComfyUI subfolder, and filename

An empty `files` list means the model cannot be installed automatically.
Explain the manual path in `license_note`; do not fabricate a direct URL or
bypass provider authentication.

Ollama chat entries are the one provider-owned exception: their signed
catalog `source.provider` is `ollama` and their `files` list is intentionally
empty. A chat pull is durable work, but completion is accepted only after the
local Ollama API returns an exact 64-character manifest digest and size from
`GET /api/tags`, plus bounded metadata and capabilities from `POST /api/show`.
That provider digest is the recorded content identity and is distinct from the
individual layer digests in an Ollama registry manifest; Jinx never invents a
file hash, walks Ollama's shared blob store, or treats it as a movable
filesystem manifest. If either API cannot provide the required identity, the
job fails closed and no installed chat asset is recorded. Chat assets retain
catalog provenance, version, and license metadata, are reconciled by logical
key on retry, and can only be removed through Ollama's `DELETE /api/delete`
after default, reference, active-job, and identity guards pass. They cannot be
moved through the Model Library folder workflow.

Hugging Face gated downloads require a token from a user who has accepted the
upstream license. CivitAI or other browser-gated sources may remain manual.
Jinx does not redistribute weights or grant rights beyond upstream licenses.

### Desktop Model Library availability

Before the desktop Model Library ships, each curated entry must have one
acquisition state in addition to its installed and hardware-compatibility
state:

- **Downloadable** — Jinx may fetch the artifact directly from its declared
  source.
- **Terms required** — the user must review or accept upstream terms before
  Jinx can fetch it.
- **Import only** — Jinx may run a compatible file the user obtained but does
  not provide the download.
- **Unavailable** — source, license, or distribution information is incomplete.

These states must not be inferred from a URL alone. No model weight belongs in
the signed application installer. Existing entries with incomplete provenance,
including the WAI NSFW entry, remain unavailable for desktop installation until
their source and license metadata are completed.

Large split-file families often share text encoders, VAEs, base weights, or
LoRAs. The downloader skips verified files already present, so registry entries
may repeat shared file declarations.

### Hardware hints

Catalog sizes and VRAM hints are advisory. Runtime memory depends on resolution,
offloading, precision, other loaded models, and workflow details. Never turn an
approximate install size into a claim of exact VRAM compatibility.

## Installed detection and downloads

Installed state is derived from the required files on disk. Registry downloads:

- run as durable jobs;
- write resumable partial files where supported;
- expose progress and errors;
- skip completed shared files; and
- never silently fall back to another model when a file is missing.

The current self-hosted UI exposes this under Settings. The accepted desktop
design moves it to Model Library with curated supported entries and a clearly
separate Imported area.

Desktop import scans only a folder the user selects. Reuse compatible files in
place rather than copying them, and label assets without verified registry
metadata as Imported. Before deletion, show defaults and conversation
references, block removal during active work, and preserve historical chats and
generated artifacts.

## Image LoRA library

Image LoRAs are not duplicate base-model entries. Jinx discovers
`.safetensors` and `.pt` files under ComfyUI's `models/loras` directory
and stores logical metadata in SQLite:

- training family
- trigger words
- default strength
- installed/compatible state

Each image registry entry declares `lora_family`. This is the training family,
not necessarily the workflow `type`; an Illustrious checkpoint can use the
SDXL graph while rejecting ordinary SDXL LoRAs.

Image requests carry an ordered stack of logical LoRA ids. The backend validates
the full stack, restores configured trigger words after prompt enhancement,
chains loaders in order, and records a versioned provenance plan. Character
profiles may keep family-specific default stacks.

Video acceleration LoRAs declared inside `video.json` belong to that video
workflow and do not appear in the image LoRA library.

## Manual installation

When automatic installation is unavailable:

1. Follow the registry entry's `source_url`.
2. Review and accept the upstream license.
3. Download the exact files expected by the entry.
4. Place them in the declared ComfyUI subfolders.
5. Update filenames in the registry if the upstream repackaging changed.
6. Restart FastAPI and verify installed detection.

`scripts/fetch-optional-model.sh <url> <subfolder> <filename>` can copy a
known direct file into a running self-hosted ComfyUI model volume. It is a
transport helper, not a license or compatibility override.
