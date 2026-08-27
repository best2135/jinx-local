---
status: accepted
---

# Evolve one repository into desktop, self-hosted, and site targets

The Tauri desktop, Next.js self-hosted edition, FastAPI backend, public static
site, and shared UI/client packages remain in this repository. The structure is
introduced incrementally rather than through a speculative monorepo rewrite.
Implementation first extracts reusable workspace components and a typed
connection layer while improving Model Library and Settings in the current web
edition, then adds the Tauri shell, and builds the public site from verified
desktop surfaces afterward.
