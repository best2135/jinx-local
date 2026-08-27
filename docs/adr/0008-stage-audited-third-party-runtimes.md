---
status: accepted
---

# Stage audited third-party runtimes instead of one opaque installer

The Windows installer contains Jinx itself. Resumable onboarding installs
Microsoft Evergreen WebView2 when needed, a pinned Jinx CPython/backend bundle,
the official standalone Ollama archive, and a separate pinned ComfyUI runtime.
It does not contain model weights, the NVIDIA driver, or a complete CUDA
Toolkit. Each desktop release is blocked unless its exact artifacts have
hashes, an SBOM, third-party notices, applicable license texts, and required
source or source references. Video ships only when its exact PyAV/FFmpeg build
has passed that audit; otherwise the desktop release marks Video unavailable.
Jinx-owned bundles and signed manifests are initially published through GitHub
Releases. Upstream-owned artifacts come from pinned official sources; Jinx may
mirror an exact artifact only after its redistribution terms and hash have
passed the same release audit.
