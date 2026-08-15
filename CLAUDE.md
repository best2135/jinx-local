# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

@AGENTS.md

## Commands

Without Docker (`./scripts/dev.sh` runs all of this together — see `AGENTS.md` "Running locally"):

```bash
npx tsc --noEmit --pretty false   # typecheck
npm run lint                      # eslint src, zero warnings allowed
npm run build                     # production Next.js build
npm run lint:python               # ruff check api
npm run check:python              # compileall + full python test suite
npm run test:python               # api/tests only (unittest discover)
```

Run a single Python test: `python -m unittest api.tests.test_jobs.TestClassName.test_method_name`
(test modules live in `api/tests/`, e.g. `test_chat_session_organization.py`, `test_jobs.py`).

There is no frontend test suite (`npm run lint`/`tsc`/`npm run build` are the only checks on `src/`) —
don't assume a `npm test` command exists.

CI (`.github/workflows/ci.yml`) runs all of the above on every push to any branch and every PR.
