# Desktop release compliance

`release_compliance.py` is the release gate for the Windows desktop. It takes
an exact dependency inventory and a cryptographically verified runtime
manifest, then writes a deterministic SBOM, notice index, source-offer report,
provenance report, and machine-readable gate report. It is deliberately
fail-closed: a report can be generated while blocked so CI and Diagnostics can
show the missing evidence, but the command exits non-zero and the installer
must not be published.

## Inventory contract

The input JSON must have exactly these top-level fields:

```text
schema = "jinx.release-compliance-inventory"
schema_version = 1
release = { app_version, runtime_version, channel, issued_at, build_id }
runtime_manifest = { manifest_id, envelope_sha256, payload_sha256, key_id,
                     signature_verified }
installer = { artifact_ids, includes_models }
components = [ ... ]
controls = { comfyui, ffmpeg, ollama, cpython, webview2, pytorch, nvidia,
             installer }
```

Components are sorted by unique `id`. Every distributed component records its
exact `version`, positive `size_bytes`, lowercase `sha256`, `hash_verified`,
`size_verified`, SPDX/custom `license_id` and URL, source URL and immutable
revision, source-offer and notice evidence, redistribution evidence, exact
build configuration, safe artifact path, distribution location, production
status, audit status, and (for staged/external runtimes) the corresponding
runtime-manifest artifact ID. A `metadata-only` component has no Jinx-staged
bytes: it must use `size_bytes: 0`, the all-zero `sha256` sentinel, and false
size/hash verification flags. Unknown fields are rejected.

`controls` make high-risk release decisions explicit instead of inferring them
from package names:

- ComfyUI requires GPL-3.0 notices and a corresponding-source bundle bound to
  the pinned source revision.
- PyAV and FFmpeg must carry the exact FFmpeg `buildconf`; `--enable-nonfree`
  always blocks, and GPL features require a source offer and notices.
- Ollama must be the official standalone ZIP with its notices.
- CPython must be the embeddable ZIP with PSF notices.
- WebView2 must record the supported `evergreen-bootstrapper` strategy and
  verified EULA/redistribution evidence. Its inventory row is metadata-only and
  the runtime manifest contains no WebView2 artifact bytes; Tauri invokes
  Microsoft's online bootstrapper. Fixed-version and standalone strategies
  remain rejected until they have a distinct exact-byte contract and audit.
- PyTorch must list the exact wheel licenses and notices.
- NVIDIA permits only an audited runtime-DLL allowlist. The driver and full
  CUDA Toolkit are host prerequisites and are never bundled.
- Ruff cannot be production-distributed, and model weights cannot be in the
  installer (or any production component).

Development fixtures use `.invalid` URLs and `placeholder` audit/evidence
states. `--development` permits parsing those fixtures; it does not make
them pass the release gate.

## Upstream evidence pack

`compliance/evidence/runtime-evidence.json` records the primary-source license
and redistribution facts for the accepted Windows runtime direction. It covers
the Tauri shell, WebView2, CPython, Ollama, ComfyUI, PyTorch, NVIDIA CUDA and
cuDNN, PyAV, FFmpeg, and the backend wheelhouse. A record is reference evidence,
not legal clearance: `audit_status: "blocked"`, a dynamic or unknown upstream
pin, a missing exact artifact, or an unresolved notice/source/build record must
remain a release blocker. No artifact digest is invented in this pack.

Run the dependency-free checker before preparing a release:

```bash
python compliance/evidence/check.py
```

It prints a deterministic JSON report and exits `1` while any evidence is
incomplete. `test_check.py` proves that the checked-in evidence remains blocked
and that even a record with otherwise complete metadata cannot pass without a
real artifact digest. The checker never downloads upstream URLs.

For the Windows beta's operator-supplied Ollama runtime, audit the exact
official standalone ZIP offline before adding its evidence to a release
inventory:

```bash
python scripts/ollama_archive_audit.py /path/to/ollama-windows-amd64.zip \
  --version 0.12.0 \
  --archive-sha256 <sha256> \
  --archive-size <bytes> \
  --source-url https://github.com/ollama/ollama/releases/download/v0.12.0/ollama-windows-amd64.zip \
  --output compliance-evidence/ollama-0.12.0-audit.json
```

The audit does not download or extract the archive. It fails closed unless the
bytes match the supplied version/hash/size and source URL, every regular
member is safe and hashed, `ollama.exe` is present, and identifiable license
and notice files are present. Their presence is retained as evidence only;
the auditor never infers third-party rights or redistribution permission.

## Release commands

Validate only the inventory shape:

```bash
python scripts/release_compliance.py validate release-inventory.json
```

Run the gate and write the bundle. The runtime envelope and trusted public key
are mandatory; the key is never taken from the inventory or downloaded data:

```bash
python scripts/release_compliance.py generate release-inventory.json \
  --runtime-manifest runtime-manifest-envelope.json \
  --public-key /secure/runtime-release-public-key.pub \
  --key-id release-2026 \
  --artifact-root dist \
  --evidence-root compliance-evidence \
  --output-dir compliance/release
```

The command writes:

```text
report.json
sbom.cyclonedx.json
THIRD-PARTY-NOTICES.txt
source-offer.json
provenance.json
```

Exit code `0` means publishable. Exit code `1` means the bundle was written
but the release is blocked. Exit code `2` means the inventory, manifest, key,
or command was malformed/unavailable. A failed release must retain the report
for remediation instead of being retried with silently changed metadata.

## Tauri hand-off

Tauri consumes only a `report.json` with `outcome: "pass"` and the matching
`runtime_manifest` digests. It may display the source/license provenance from
the reports, but it must independently verify the signed runtime envelope,
the artifact sizes, and SHA-256 hashes before any process is started. The
compliance tool does not grant model or runtime rights; model catalogs and
their license acceptance flow remain independent.
