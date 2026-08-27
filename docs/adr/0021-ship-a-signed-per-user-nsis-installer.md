---
status: accepted
---

# Ship a signed per-user NSIS installer first

The first Windows distribution is a signed NSIS executable installed per user.
MSI is deferred until managed enterprise deployment becomes a demonstrated
need. Windows code signing authenticates the application, while a separate
public key embedded in Tauri verifies signed runtime manifests and every
manifest names the expected hash of each staged artifact.
