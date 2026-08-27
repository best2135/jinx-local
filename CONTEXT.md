# Jinx

Jinx is a private desktop AI workspace for chatting, creating images and video, and coding with models that run on the user's own computer.

## Language

**Local inference**:
Model inference and user-content processing performed on the user's own computer. Network access is limited to explicit model downloads and tools the user deliberately enables.
_Avoid_: Offline-only, no-network, cloud-assisted inference

**Workspace**:
A focused area of Jinx for a distinct activity, such as Chat, Studio, or Code.
_Avoid_: Product, service, module

**Desktop edition**:
The mainstream supported Windows distribution of Jinx that owns its runtime and guides the user to a working local model.
_Avoid_: Tauri wrapper, web app, Windows build

**Self-hosted edition**:
The advanced distribution of Jinx for technical users who operate its services themselves, initially through the existing Linux and Docker workflow.
_Avoid_: Desktop edition, standard installer

**Managed runtime**:
The private set of local inference services owned, versioned, started, and repaired by the Jinx desktop app.
_Avoid_: Local stack, external installation, Docker stack

**Onboarding**:
The guided first-run experience that prepares Jinx and ends with the user's first successful local chat response.
_Avoid_: Landing page, Settings, installer

**Model Library**:
The Jinx workspace for discovering, installing, updating, and removing compatible model assets from curated sources.
_Avoid_: Models settings, model store

**Download queue**:
The durable, application-wide queue for runtime and model transfers. One transfer is active at a time; its state remains visible across workspaces and resumes after restart.
_Avoid_: Model card progress, browser download, install modal

**Starter model**:
The hardware-compatible chat model recommended during onboarding to reach the user's first successful local response.
_Avoid_: Default model, bundled model, required model

**Supported model**:
A curated model whose source, license, hardware needs, files, and compatibility Jinx has validated for the Model Library.
_Avoid_: Available model, arbitrary model, model tag

**Model availability**:
The distribution status of a Model Library entry: Downloadable, Terms required, Import only, or Unavailable. Availability describes what Jinx may help the user obtain; it is separate from whether the hardware can run the model.
_Avoid_: Compatibility, installed state, supported model

**Imported model**:
A user-supplied model that Jinx can attempt to run but does not represent as a tested or supported Model Library option.
_Avoid_: Supported model, custom supported model

**Character Library**:
The Chat-adjacent workspace for creating and maintaining reusable character profiles, permissions, memory, and lore.
_Avoid_: Characters settings, character picker

**Jinx backup**:
A portable export of user-authored state and, optionally, generated media. It records model references but excludes replaceable model weights and managed runtime files.
_Avoid_: Model bundle, runtime image, full installation

**Jinx Library**:
The user-selected folder that owns generated media and its portable metadata for the desktop archive. Exported or downloaded files are copies; the Library remains authoritative.
_Avoid_: Model Library, Downloads folder, runtime data

**Support bundle**:
A reviewable diagnostics export containing selected logs and system/runtime facts that the user explicitly saves or shares. It is not uploaded automatically and excludes credentials and user content by default.
_Avoid_: Telemetry, crash upload, Jinx backup

**Capability support**:
The measured readiness of one Jinx activity—Chat, Image, or Video—on the current computer, reported independently as supported, limited, or unavailable.
_Avoid_: Global compatibility, minimum system score

**Runtime manifest**:
The signed, versioned record binding a desktop release to exact backend, Ollama, ComfyUI, WebView2 strategy, Python package, and native-runtime artifacts with their hashes and compatibility information.
_Avoid_: Latest versions, dependency list, model catalog

**Desktop handshake**:
The authenticated startup response that reports API version, runtime-manifest version, component health, and supported capabilities before the desktop enables workspaces.
_Avoid_: Health check, ping, best-effort compatibility

**Signed model catalog**:
The independently refreshable, signature-verified list of curated Model Library entries and their source, version, hash, license, acquisition state, and compatibility metadata.
_Avoid_: Runtime manifest, model registry file, remote marketplace

**Release compliance bundle**:
The release-specific SBOM, third-party notices, license texts, artifact hashes, and required source or source references distributed with Jinx.
_Avoid_: Legal page, generic license list

**Release channel**:
The signed update stream selected for a desktop installation: Stable by default or explicitly opted-in Beta. A channel controls release cadence, not model availability.
_Avoid_: Edition, version, automatic preview

**Diagnostics**:
The Jinx workspace for understanding and repairing runtime, GPU, storage, and service problems.
_Avoid_: System settings, advanced settings

**Settings**:
The workspace for durable user preferences that do not install assets or repair the managed runtime.
_Avoid_: Setup, control center, administration
