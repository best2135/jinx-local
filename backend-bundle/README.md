# Jinx backend bundle

This directory defines the input contract for the Windows backend runtime.
The builder does not download dependencies and never uses system Python or
`pip`; an operator supplies an official CPython embeddable ZIP and a complete
wheelhouse whose files are listed in a lock file.

## Build

Create a release lock by copying `lock.example.json`, replacing every
development URL and digest with audited values, and listing every resolved
production wheel (including transitive dependencies). Then run from the
repository root:

```text
python scripts/backend_bundle.py build backend-bundle/backend.lock.json \
  --cpython-archive input/python-3.12.8-embed-amd64.zip \
  --wheelhouse input/wheelhouse \
  --api-root api \
  --scripts-root scripts \
  --output dist/jinx-backend-0.1.0-windows-x86_64.zip
```

Before creating the wheelhouse, verify that the source inputs remain separated
and exactly pinned:

```text
python scripts/check_python_requirements.py --json
```

The lock and wheelhouse must be derived from `api/requirements.txt` only.
`api/requirements-dev.txt` is a separately hash-locked development input and
must not be resolved, copied, or staged into this bundle. Generated bundle
inventory records explicitly identify `dependency_scope: production`, the
`api/requirements.txt` input, and production scope on every component.

The lock is validated before any files are staged. The output is an atomic,
deterministic ZIP. A sibling `.metadata` directory contains the final archive
size/digest plus `inventory.json`, `provenance.json`, `sbom.cyclonedx.json`,
and the notice index. No model weights, CUDA Toolkit/driver, tests, caches,
secrets, user data, Ruff, or other development tooling can enter the bundle.

The ZIP extracts to the layout consumed by the managed runtime:

```text
python/python.exe
python/python312._pth
python/Lib/site-packages/
backend/api/
backend/scripts/{model_catalog.py,runtime_manifest.py}
backend/entrypoint.py
```

The `_pth` file is owned by the bundle and contains only the embedded standard
library, the executable directory, `Lib/site-packages`, the sibling `backend`
source directory, and `import site`.
The runtime may launch `python -m uvicorn api.main:app` from `backend`, or use
the equivalent `backend/entrypoint.py`; both resolve to loopback-only defaults.

## Lock requirements

`lock.example.json` is a development-only shape fixture. Production locks must
use `https`, official CPython FTP paths, immutable source revisions, lowercase
SHA-256 values, exact wheel filenames/tags, SPDX identifiers, and license files
present inside every archive. `.invalid` URLs are accepted only when running
synthetic development tests. The lock is sorted and canonicalized before its
digest is recorded in `provenance.json`.

The generated metadata is an input to the release compliance inventory; it is
not a substitute for the signed runtime manifest or the separate ComfyUI,
Ollama, WebView2, and model-license audits.
