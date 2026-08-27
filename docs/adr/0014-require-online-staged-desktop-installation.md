---
status: accepted
---

# Require online staged installation for the first desktop release

The first desktop release supports one signed per-user installer and requires
internet access while onboarding installs the managed runtime and first model.
Ordinary inference remains local afterward. Jinx does not initially publish a
portable ZIP or offline runtime-and-model bundle because those formats create
separate signing, update, ownership, and redistribution contracts. An audited
offline installer may be designed later.
