# Desktop runtime manifests

A runtime manifest is the signed release contract used by the Windows desktop
before it downloads or starts a managed runtime. It binds one application
release to the exact backend, Ollama, ComfyUI, and WebView2 strategies and to
the artifacts that implement them. Model weights are deliberately outside this
contract: `bundled_models` must be an empty array, and starter/model-library
downloads use their own signed catalog and license flow.

## Contract

`manifest.json` is the payload. It is strict JSON with these top-level fields:

- `schema`, `schema_version`, and `manifest_id` identify the contract.
- `release` contains the app version, runtime version, channel, and explicit
  UTC issue time.
- `target` binds Windows 11, architecture, and the minimum NVIDIA driver.
- `compatibility` binds API/client version ranges, required components, and
  `chat`, `image`, and `video` capability status.
- `components` must contain exactly `backend`, `ollama`, `comfyui`, and
  `webview2`, each with its accepted strategy, version, and artifact IDs.
  WebView2's Microsoft-managed Evergreen strategy is the one exception:
  `components.webview2.artifact_ids` must be an empty array because Tauri
  invokes Microsoft's online bootstrapper; Jinx does not stage WebView2
  bytes. Its component version is the `0.0.0` dynamic-policy sentinel, not an
  assertion about the installed Microsoft runtime. All other components must
  reference one or more artifacts.
- `artifacts` contains one or more sorted records. Each record has an HTTPS
  URL, safe download filename, positive byte size, lowercase SHA-256 digest,
  SPDX/license notice, source revision, audit status, SBOM URL, and notices
  URL. An artifact must be referenced by exactly one component and its version
  must match that component.
- `rollback` requires a database snapshot, retention of the previous runtime,
  immediate-previous migration compatibility, and preservation of user data.

Unknown fields, duplicate JSON keys, floating-point values, non-ASCII strings,
unknown strategies/capabilities, unsafe filenames, non-HTTPS URLs, invalid
versions, missing provenance, and unreferenced artifacts are rejected. A
release artifact must use `audit_status: audited`; `example-only` is accepted
only with an explicit development flag.

## Signed envelope

The published file is an envelope with exactly these fields:

```json
{
  "algorithm": "Ed25519",
  "envelope_version": 1,
  "key_id": "release-2026",
  "payload_sha256": "<lowercase SHA-256 of canonical payload>",
  "payload": { "...": "manifest payload" },
  "signature": "<unpadded base64url Ed25519 signature>"
}
```

The signature covers the canonical payload bytes only. Canonical JSON is UTF-8
compact JSON with lexicographically sorted object keys, no insignificant
whitespace, ASCII escaping, and no floating-point values. Arrays are ordered by
the schema (artifact and ID lists must already be sorted). The payload digest
is checked before signature verification. `key_id` is not trusted by itself:
the desktop maps it to an embedded, release-approved 32-byte Ed25519 public
key and rejects any other key ID.

After signature verification, the desktop checks its Windows build,
architecture, client/API versions, GPU vendor, and required capabilities. It
downloads every artifact over HTTPS into a temporary path, streams its exact
size and SHA-256, and atomically promotes it only after all checks pass. A
missing, extra, incompatible, tampered, or unsigned input stops installation;
the desktop must not execute a partially verified artifact.

The `runtime_manifest.py` module is also the publisher reference
implementation. It intentionally uses no new application dependency: it uses
an existing `cryptography` installation when present and otherwise invokes
OpenSSL 3. If neither is available, signing/verification fails clearly.

## Commands

Validate a real release payload (placeholders are rejected):

```bash
python scripts/runtime_manifest.py validate release-manifest.json
```

Sign it with a protected Ed25519 private key. Keep the private key outside the
repository and CI logs:

```bash
python scripts/runtime_manifest.py sign release-manifest.json \
  --private-key /secure/release-key.pem \
  --key-id release-2026 \
  --output release-envelope.json
```

Verify the envelope against the trusted public key and the desktop target:

```bash
python scripts/runtime_manifest.py verify release-envelope.json \
  --public-key /secure/release-public-key.pem \
  --key-id release-2026 \
  --windows-build 22621 \
  --client-version 0.1.0 \
  --api-version 0.1.0 \
  --capability chat \
  --capability image \
  --artifact-root /path/to/downloads
```

`--artifact-root` requires a file named by every artifact's
`download_name`; alternatively repeat `--artifact ARTIFACT_ID=FILE_PATH` for
explicit paths. Omitting both verifies the signed contract but not downloaded
bytes. The Tauri installer should use the same artifact checks before moving
files into managed runtime directories.

### WebView2 packaging binding

The first desktop release has one deliberately explicit WebView2 mapping:

```text
Tauri bundle.windows.webviewInstallMode = { type: "downloadBootstrapper", silent: true }
runtime manifest components.webview2.strategy = "microsoft-evergreen-bootstrapper"
Jinx-staged WebView2 artifact IDs = []
proprietary WebView2 bytes bundled by Jinx = false
```

`scripts/desktop_release.py` checks this relationship during both the
packaging preflight and signed-input verification. The Tauri build script
reads the effective checked-in, platform, and CLI-overlay config and embeds
the same mapping into the shell; the native manifest verifier rejects a
signed manifest with any other WebView2 strategy or a staged WebView2
artifact. Embedded bootstrapper, offline-installer, and fixed-runtime modes
are intentionally rejected until each has a distinct exact-byte manifest
design and Microsoft redistribution review. This keeps config drift from
silently adding proprietary runtime bytes to an installer.

The development fixture is intentionally not a release:

```bash
python scripts/runtime_manifest.py validate \
  runtime-manifests/development/manifest.json --development
python scripts/runtime_manifest.py verify \
  runtime-manifests/development/envelope.json \
  --public-key runtime-manifests/development/public-key.pub \
  --key-id dev-example-2026 --development
```

It uses `.invalid` URLs, `example-only` provenance, no model weights, and a
development-only public key. It must never be embedded as a production trust
anchor.

## Tauri integration contract

### First-run bootstrap

The desktop does not ship runtime archives or a manifest fixture. A production
build must compile all five `JINX_RUNTIME_MANIFEST_BOOTSTRAP_*` values into the
signed shell: HTTPS URL, exact envelope SHA-256, manifest ID, runtime version,
and embedded key ID. The release preflight rejects missing, development, or
placeholder values and binds the pins to the selected envelope. On first run,
Tauri fetches that URL with HTTPS-only redirects, verifies the embedded
Ed25519 key plus every pin, and atomically caches the envelope under its
Jinx-owned app-data directory. Later starts use only that verified cache when
offline; a failed or mismatched cache is never promoted or executed.

The future verifier should treat the Python implementation and this document
as the wire contract:

1. Parse the envelope as strict JSON and reject duplicate keys or unknown
   fields. Require `envelope_version == 1` and `algorithm == "Ed25519"`.
2. Require a key ID in the embedded allow-list. Decode its raw 32-byte public
   key; do not accept a public key supplied by the downloaded envelope.
3. Validate the payload schema and compatibility against the current desktop.
   Require `bundled_models == []` and all four component strategies exactly.
4. Serialize the payload with sorted object keys, compact separators, ASCII
   escaping, and UTF-8; compare `payload_sha256`, then verify the unpadded
   base64url signature over those exact bytes.
5. For each artifact, require HTTPS, stream to a temporary file, check
   `size_bytes` and lowercase SHA-256, and atomically install only after every
   artifact succeeds. Preserve the manifest's source/license/provenance data
   beside the staged runtime for Diagnostics and compliance reporting.
6. Snapshot SQLite before a migration, retain the prior compatible runtime,
   and follow the `rollback` contract if installation or restart fails.

The fixture's PEM public key is for parser tests only. Production Tauri code
must embed a separately managed release key and rotate it by an explicit,
versioned trust policy.

The signed build receives that trust anchor through the protected
`JINX_RUNTIME_MANIFEST_PUBLIC_KEY` and `JINX_RUNTIME_MANIFEST_KEY_ID` inputs.
`src-tauri/build.rs` validates the 32-byte Ed25519 key, requires its ID to
match `JINX_RUNTIME_MANIFEST_BOOTSTRAP_KEY_ID`, and compiles the anchor into
the shell. Missing, zero-valued, development, malformed, or mismatched
production inputs stop the build. The unsigned verification workflow selects
`JINX_DESKTOP_TRUST_MODE=development` explicitly; that fixture-backed binary
is never production-trusted.
