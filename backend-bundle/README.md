# Jinx backend bundle

This directory defines the input contract for the Windows backend runtime.
The builder does not download dependencies and never uses system Python or
`pip`; an operator supplies an official CPython embeddable ZIP and a complete
wheelhouse whose files are listed in a lock file.

## Build

First generate the resolver report from the complete Windows CPython 3.12
wheelhouse. The command reads each wheel's `METADATA`, `WHEEL`, and `RECORD`,
but receives artifact/source URLs, immutable source revisions, and SPDX license
files from an explicit audited manifest. It never downloads or invokes `pip`:

```text
python scripts/backend_bundle.py generate-resolver-report \
  --wheelhouse input/wheelhouse \
  --requirements api/requirements.txt \
  --audit-manifest input/backend-bundle-audit.json \
  --output input/windows-cp312-resolver.json
```

The audit manifest uses schema `jinx.backend-bundle-audit-input` (version 1):

```json
{
  "schema": "jinx.backend-bundle-audit-input",
  "schema_version": 1,
  "api": {"source_url": "https://…", "source_revision": "<immutable revision>"},
  "wheels": [{
    "filename": "example-1.0.0-py3-none-any.whl",
    "url": "https://…/example-1.0.0-py3-none-any.whl",
    "source_url": "https://…",
    "source_revision": "<immutable revision>",
    "license": {"spdx_id": "MIT", "url": "https://…", "files": ["example-1.0.0.dist-info/LICENSE.txt"]}
  }]
}
```

Values such as `unknown`, `inferred`, `mixed`, or `LicenseRef-*` are rejected;
the command will not invent provenance or license evidence. The wheelhouse
must contain exactly the audited `.whl` files. Missing or ambiguous dependency
markers, unresolved `Requires-Dist` entries, duplicate distributions, invalid
`RECORD` hashes/sizes, and unreachable extra wheels fail closed. Output is
canonical and atomically published, so repeated runs over unchanged inputs are
byte-for-byte deterministic.

Then create a release lock from the report and other operator-supplied bytes.
The lock generator also does not download, invoke `pip`, inspect a system
interpreter, infer licenses, or resolve dependencies:

```text
python scripts/backend_bundle.py generate-lock \
  --cpython-archive input/python-3.12.8-embed-amd64.zip \
  --cpython-metadata input/python-3.12.8-embed-amd64.json \
  --wheelhouse input/wheelhouse \
  --resolver-report input/windows-cp312-resolver.json \
  --output backend-bundle/backend.lock.json
```

The CPython metadata must use schema `jinx.cpython-archive-metadata` (version
1), and bind the archive filename, official URL, byte size, SHA-256, CPython
tag, PSF-2.0 license, and in-archive license files. The resolver report must
use schema `jinx.backend-bundle-resolver-report` (version 1), target Windows
x86_64 CPython 3.12, bind the SHA-256 of `api/requirements.txt`, and list every
production wheel exactly once. Each wheel record supplies its filename,
version, size, SHA-256, Windows-compatible tags, HTTPS artifact/source URLs,
immutable source revision, explicit SPDX license and in-archive license files,
plus sorted resolved `Requires-Dist` edges (`name`, `version`, and the exact
metadata `requirement` string). The report must contain the complete reachable
production graph: missing, extra, development, duplicate, or unreachable
distributions are rejected.

After generating the lock, run the builder from the repository root:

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
