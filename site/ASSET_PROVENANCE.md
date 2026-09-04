# Static-site asset provenance

The acquisition site currently ships no product screenshots, generated media,
fonts, analytics, or remote embeds. The page is intentionally HTML, CSS, and
one local theme script until screenshots can be captured from verified Jinx
surfaces with deterministic demo data.

When an asset is added, record its source surface, capture date, deterministic
fixture, license, and intended section here before placing it under
`site/public/`. The Vite target is deliberately isolated from the repository
`public/` directory so acquisition files cannot be copied into the installed
desktop bundle.

The copy on this page follows the current self-hosted topology documented in
`ARCHITECTURE.md`: Next.js and FastAPI coordinate with local Ollama and ComfyUI
services. Optional search, public-page reading, and MCP tools are separate,
explicit network operations and are disabled by default.
