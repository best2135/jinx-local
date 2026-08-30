# Development compliance fixture

`inventory.json` is deliberately not a release inventory. It uses placeholder
URLs and unaudited evidence to mirror the current desktop composition without
claiming that any binary, wheel, model, or license has been audited. It also
demonstrates the known blockers: ComfyUI GPL source/notice evidence, FFmpeg
nonfree flags, NVIDIA toolkit/driver distribution, missing runtime notices,
Ruff in production metadata, and model weights declared in installer controls.
The WebView2 row is metadata-only: Microsoft/Tauri owns the online Evergreen
bootstrapper and no WebView2 executable is staged by Jinx. It uses the explicit
zero-byte/all-zero-digest sentinel, and its EULA evidence remains a deliberate
release blocker until audited.

Regenerate the checked-in blocked outputs with:

```bash
python scripts/release_compliance.py generate \
  compliance/development/inventory.json \
  --runtime-manifest runtime-manifests/development/envelope.json \
  --public-key runtime-manifests/development/public-key.pub \
  --key-id dev-example-2026 --development \
  --output-dir compliance/development/output
```

The command must exit `1`; `output/report.json` must remain `blocked`. The
development public key and runtime envelope are test fixtures only and must
not be used as production trust anchors.
