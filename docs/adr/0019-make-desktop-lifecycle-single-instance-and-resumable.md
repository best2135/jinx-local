---
status: accepted
---

# Make the desktop lifecycle single-instance and resumable

Only one Jinx desktop instance owns the managed runtime; a second launch focuses
the existing window. Closing Jinx safely pauses active downloads, persists their
queue state, and stops managed processes. The next launch resumes eligible
downloads. The shell opens immediately with a bounded Starting local AI state;
a failed start follows the one-restart policy and then opens Diagnostics with
preserved logs and an explicit repair action.
