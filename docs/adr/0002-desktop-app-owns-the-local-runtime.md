---
status: accepted
---

# Let the desktop app own the local runtime

The mainstream Jinx desktop release will install, version, start, stop, and repair its own compatible Ollama, ComfyUI, and backend processes instead of requiring Docker or arbitrary global installations. This makes installation and support predictable for non-technical users; importing existing model storage may be offered as an advanced option without making external runtime state part of the supported default path.
