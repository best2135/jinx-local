# Development model-catalog fixture

`catalog.json` mirrors the shape of the current image/video registries and
includes an explicit Ollama-rights example. It is metadata only: no model
weights are present, and every URL, hash, size, source revision, license link,
and provenance record is a placeholder marked `example-only`. It must never be
used as a production download catalog.

`envelope.json` is signed by the development-only public key in
`public-key.pub`; the private key is intentionally not stored in the
repository. Use `--development` to validate or verify this fixture. The report
command demonstrates the expected policy states: direct entries are
downloadable, FLUX is terms-required and never mirrored, Juggernaut is
browser-manual/import-only, and incomplete WAI/Ollama metadata is unavailable.
