# Development model-catalog fixture

`catalog.json` mirrors the shape of the current image/video registries and
includes two researched private-beta starter candidates. It is metadata only:
no model weights are present. The Qwen Ollama entry records the provider-owned
manifest identity, total provider-reported size, and layer identities, while
SDXL records an immutable Hugging Face revision, file hash, and size. The
remaining entries are intentionally `example-only` placeholders. This fixture
is development-only and must never
be used as a production download catalog.

`envelope.json` is signed by the development-only public key in
`public-key.pub`; the private key is intentionally not stored in the
repository. Use `--development` to validate or verify this fixture. The report
command demonstrates the expected policy states: Qwen is provider-owned and
downloadable, SDXL and FLUX are terms-required and never mirrored, Juggernaut
is browser-manual/import-only, and incomplete WAI metadata is unavailable.
