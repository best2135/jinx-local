---
status: accepted
---

# Own desktop processes behind authenticated loopback

The Windows desktop edition will install per user and launch its pinned backend, Ollama, and ComfyUI runtimes as Jinx-owned child processes rather than machine services or arbitrary global installations. The embedded frontend reaches FastAPI through a loopback-only HTTP endpoint using an available port and fresh per-launch token; the first release requests no firewall access, stops managed processes when Jinx exits, and attempts only one automatic component restart before directing the user to Diagnostics.
