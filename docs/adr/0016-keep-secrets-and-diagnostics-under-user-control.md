---
status: accepted
---

# Keep secrets and diagnostics under user control

The desktop edition stores Hugging Face tokens, MCP credentials, and comparable
secrets in Windows Credential Manager through the Tauri layer; SQLite keeps only
non-secret configuration and credential references. The first beta performs no
automatic telemetry or crash upload. Diagnostics can create a reviewable
support bundle that excludes credentials and user content by default, and the
user explicitly chooses whether to save or share it.
