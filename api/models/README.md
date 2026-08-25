# Model registry

`image.json` / `video.json` are the hot-swappable model lists for
`image_models.py` / `video_models.py` — loaded via `api/model_registry.py`.

**To add or swap a model:** add/edit an entry here, then place the matching
checkpoint file(s) in ComfyUI's `models/checkpoints` (or `models/diffusion_models`
/ `models/unet`, `models/clip`, `models/vae` for split-file models like Flux and
Wan) directory. No Python code changes needed. Restart the FastAPI process to
pick up the new registry (it's loaded once at import time).

`${VAR_NAME}` in a string value is substituted from `config.py`'s env vars at
load time (currently just `${COMFYUI_CKPT}` on the `juggernaut` image entry) —
everything else is a literal filename that must exist in ComfyUI's models
folder.

Each image model also declares a `lora_family`. This is the training family
used for compatibility checks, which is deliberately separate from the graph
loader `type`: for example WAI-NSFW-Illustrious uses the SDXL checkpoint graph
but accepts `illustrious` LoRAs, while SDXL Base accepts `sdxl` LoRAs.

## Image LoRA library

Image LoRAs are independent from the base-model registry. Place `.safetensors`
or `.pt` files in ComfyUI's `models/loras/` directory, then open Settings →
Models. Jinx discovers them automatically and stores only their metadata in
SQLite. Configure the training family, optional comma-separated trigger words,
and default strength before selecting a new file.

The Image workspace and paired phone can build an ordered stack of up to four
compatible LoRAs. The API accepts logical LoRA ids rather than filesystem paths,
resolves the complete stack before starting a job, restores configured trigger
words after local prompt enhancement, chains ComfyUI `LoraLoader` nodes in the
selected order, and stores a versioned plan in generation provenance. Character
profiles can save a separate default stack per training family. Video model
LoRAs such as Wan Lightning remain owned by `video.json` and are excluded from
the image library.

The provenance shape reserves `schedule` and `mask` fields for ComfyUI's hook
keyframes and conditioning masks. They are currently `null`; exposing those
features requires explicit mask/timeline controls rather than guessing values
from an ordinary image prompt.

Every entry must also carry a non-empty `"capabilities"` array (e.g.
`["text_to_image"]`, `["text_to_video", "image_to_video"]`) — `model_registry.py`
raises at load time if one is missing. Valid values are the `api/capabilities.py`
`Capability` enum's six members; `api/capabilities.installed_models_for()` is
how a caller asks for "an installed model that can do X" without hardcoding
model keys.

**`video.json`'s `wan22` entry ships with placeholder filenames** matching
the Comfy-Org repackaged Wan 2.2 14B naming convention at the time this was
written — this space moves fast and repackaging names drift. Verify the
exact filenames against whatever you actually download and update the JSON
to match; `video_models.py` raises a clear error (via ComfyUI's own
validation) rather than silently falling back if a checkpoint is missing, so
a filename mismatch surfaces immediately, not as a mysterious hang.

## Downloading from the app (recommended)

Settings → Models lists every entry below with its size, license, and
install status, and can download `base` (already installed by
`scripts/install.sh`), `flux`, and `wan22` directly — no terminal needed. Flux
is gated on Hugging Face, so it needs a Hugging Face token pasted into
Settings first (an account with the FLUX.1-dev license accepted). Juggernaut
XL is CivitAI-only and CivitAI blocks programmatic downloads, so it always
stays a manual step (Settings shows the same instructions as the table
below). This reads the `install` block each registry entry carries
(`size_gb`, `license`, `files` — the URLs/subfolders/filenames to fetch) —
see `api/models_download.py`.

The manual path below still works and is the only option for Juggernaut, or
if you'd rather not put a Hugging Face token in the app.

## Optional models (not auto-installed)

`scripts/install.sh` only auto-downloads the `base` image model (SDXL 1.0,
permissively licensed, ~6.5GB). These three are left out — large downloads,
and in one case a license that needs a deliberate opt-in:

| Registry entry | Where to find it | Target subfolder | Notes |
|---|---|---|---|
| `juggernaut` (image) | CivitAI — search "Juggernaut XL" | `models/checkpoints/` | CivitAI increasingly gates programmatic downloads behind an account/API key; a browser download + manual copy into the volume may be simpler than scripting it. |
| `flux` (image) | Hugging Face — `black-forest-labs/FLUX.1-dev` (unet/clip/vae) | `models/diffusion_models/`, `models/text_encoders/`, `models/vae/` | **Non-commercial license (Black Forest Labs)** — read it before use, this repo does not redistribute the weights or imply a license grant. Gated on Hugging Face; needs an accepted-license account + token. |
| `wan22` (video) | Hugging Face — search "Comfy-Org Wan 2.2 repackaged" | `models/diffusion_models/`, `models/text_encoders/`, `models/vae/` | ~30GB total across the high-noise/low-noise UNETs + clip + vae. Repackaging filenames drift over time — always verify against `video.json` after downloading. |

Once downloaded into the right subfolder (matching the filename already in
`image.json`/`video.json`, or after you edit the JSON to match what you
actually got), use `scripts/fetch-optional-model.sh <url> <subfolder>
<filename>` to pull a file straight into the running `comfyui` container's
model volume, or copy it in by hand. Restart the `api` container afterward
(`docker compose restart api`) to pick up any registry JSON edits.
