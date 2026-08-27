---
status: accepted
---

# Import existing state through explicit user-selected flows

Desktop onboarding and Settings may import a Jinx backup, while Model Library
may connect a folder the user selected and reuse compatible model files in
place. Jinx does not silently search Docker volumes, databases, home folders,
or other arbitrary paths for previous installations. This keeps migration
under the user's control and avoids guessing ownership or mutating advanced
self-hosted state.
