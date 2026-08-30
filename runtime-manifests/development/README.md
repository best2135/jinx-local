# Development runtime-manifest fixture

This directory is a verifier fixture, not a releasable runtime. The artifact
URLs, source references, SBOM links, and notices intentionally use
`example.invalid`; every staged artifact is marked `example-only`, and the
manifest contains no model weights, credentials, or WebView2 artifact bytes.
WebView2 is represented only by its Microsoft-managed dynamic Evergreen
strategy. A release manifest must use real, audited URLs and provenance and
must pass validation without `--development`.

`envelope.json` is signed by the development-only Ed25519 key represented by
`public-key.pub`. The corresponding private key is intentionally not stored in
the repository. Never trust this key in a production Tauri build.
