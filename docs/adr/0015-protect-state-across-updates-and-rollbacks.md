---
status: accepted
---

# Protect user state across updates and rollbacks

Before a desktop update applies a database migration, Jinx creates an automatic
local snapshot. Database changes remain readable by at least the immediately
previous rollback version; when that compatibility cannot be proven, Jinx
refuses the rollback instead of risking user data. Recovery preserves models,
generated media, and authored state.
