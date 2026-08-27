---
status: accepted
---

# Version desktop compatibility and model-catalog contracts

Before enabling workspaces, the desktop performs an authenticated handshake for
the API version, runtime-manifest version, component health, and supported
capabilities. An incompatible combination opens repair instead of attempting
best-effort calls. The curated model catalog may refresh independently only
when its signature verifies. Installed assets remain pinned by source, version,
and hash, and a material source or license change requires renewed user review.
