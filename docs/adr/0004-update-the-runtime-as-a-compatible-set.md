---
status: accepted
---

# Update the managed runtime as a compatible set

Jinx will version its application and managed runtime against a tested compatibility manifest rather than letting Ollama, ComfyUI, and the backend independently drift to their latest releases. The Jinx backend and ComfyUI keep separate pinned environments so either can be replaced without mutating the other's dependencies. Models remain separately managed assets, allowing application and runtime updates to be signed, atomic, and repairable without silently replacing large weights or changing model licenses and behavior. An update may download after notification, but installation waits for an application restart with no active job and retains a rollback point. Stable is the default signed release channel; Beta is an explicit opt-in, and Jinx never silently moves an installation between them.
