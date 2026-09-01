# Signed Model Library catalog

The Model Library catalog is an independently signed metadata contract. It is
not the runtime manifest and it never contains model weights. A catalog refresh
must verify against the catalog trust key before it can create an acquisition
or update action.

## Payload

`catalog.json` has exactly these top-level fields:

- `schema: "jinx.model-catalog"` and `schema_version: 1`;
- `catalog_id`, `catalog_version`, `issued_at`, and `min_client_version`;
- sorted `entries`.

Every entry has a stable `key`, `kind` (`chat`, `image`, `video`, or `lora`),
registry-shaped label/capabilities, version, source provider/URL/revision,
file records, license identifier/URL/acceptance flag, attribution, explicit
rights, acquisition mode, NVIDIA/architecture hardware hints, byte storage
hints, pinned-hash update semantics, declared availability, blocked reasons,
and provenance status. File records carry URL, safe filename/subfolder,
lowercase SHA-256, and exact byte size. Ollama chat entries may additionally
carry a typed `provider_identity` with the exact provider model, manifest
SHA-256/size, and sorted layer SHA-256/size records; the manifest identity is
the value reported by Ollama `/api/tags`, while the individual provider layers
are not filesystem files. Catalogs contain metadata only.

Acquisition mode is policy, not presentation:

- `direct` can become `downloadable` only when source, version, license,
  attribution, rights, and every file's URL/hash/size are present;
- `gated-user-authorized` becomes `terms-required` and requires a recorded user
  acceptance before a download action;
- `browser-manual` is `import-only` and never creates a Jinx download;
- `blocked` is `unavailable` and cannot create an action.

Gated/manual sources must use `mirror_policy: forbidden`. Restricted or
non-commercial sources may never use `allowed-after-audit`. Missing source,
license, version, file hash, or size is surfaced as an unavailable entry rather
than silently promoted to downloadable. Ollama entries carry explicit model
rights and, when downloadable, an exact provider identity; Ollama's runtime
license does not grant rights to model weights. Their acquisition remains a
provider pull and never a generic URL download or Jinx mirror.

Only a `VerifiedCatalog` returned after envelope signature verification may be
passed to the download-action selector; a raw or unsigned payload can be
reported for diagnostics but cannot produce download entries.

Every entry uses `update.strategy: pinned-hash` and
`material_change_requires_acceptance: true`. The source URL/revision and full
license object form the material acceptance fingerprint. If either changes,
the desktop must require fresh terms acceptance, even when the entry key is
unchanged.

## Envelope and canonical bytes

The envelope has exactly the same six fields as the runtime-manifest envelope:
`envelope_version`, `algorithm`, `key_id`, `payload_sha256`, `payload`, and
`signature`. The signature is Ed25519 over canonical compact UTF-8 JSON of the
payload: sorted object keys, ASCII escaping, no insignificant whitespace, and
no floating-point values. The desktop trusts only its embedded catalog
key-ID→public-key map; it never accepts a key supplied by the envelope.

## Publisher commands

```bash
python scripts/model_catalog.py validate catalog.json
python scripts/model_catalog.py report catalog.json
python scripts/model_catalog.py sign catalog.json \
  --private-key /secure/catalog-release-key.pem \
  --key-id catalog-2026 \
  --output catalog-envelope.json
python scripts/model_catalog.py verify catalog-envelope.json \
  --public-key /secure/catalog-release-public-key.pem \
  --key-id catalog-2026 \
  --client-version 0.1.0
```

Provider-owned Ollama chat entries are hydrated only from a model that is
already pulled into the controlled Ollama service. The audit compares the
local `/api/tags` digest and size with the exact official registry manifest,
checks bounded `/api/show` chat capabilities, and records every registry
layer. It never walks Ollama's private store or pulls weights. For the
private-beta release source:

```bash
ollama pull qwen3.5:9b
python scripts/model_catalog.py audit-ollama \
  desktop-private-beta-release/catalog.json \
  --entry-key qwen3.5:9b \
  --output /secure/qwen3.5-9b.catalog.json \
  --audit-output /secure/qwen3.5-9b.ollama-audit.json
```

The command refuses to write a catalog until the local digest, provider size,
and all registry layers are captured and consistent. The generated catalog is
the only payload eligible for the normal external `sign` step; a checked-in
release source already carries the exact audited provider identity and remains
the single beta catalog input for signing.

Use `--development` only for the fixture under `model-catalog/development`;
real releases reject `example-only` provenance and `.invalid` URLs. The report
command emits deterministic JSON with each effective status and blocked reason.

## Later integration contract

### First-run bootstrap

The desktop does not ship model weights or a catalog fixture. A production
build must compile all five `JINX_MODEL_CATALOG_BOOTSTRAP_*` values into the
signed shell: HTTPS URL, exact envelope SHA-256, catalog ID, catalog version,
and embedded key ID. Preflight rejects missing, development, or placeholder
values and binds the pins to the selected envelope. If no update set is
staged, Tauri fetches and verifies this catalog before onboarding, atomically
caches it in the managed update directory, and writes only its embedded trust
key for the API. A previously verified cache is usable offline; an invalid,
unhashed, wrong-version, or wrong-key envelope never becomes a runtime config.

### Tauri

1. Fetch the catalog as an explicit network operation and parse strict JSON.
2. Require the expected envelope version/algorithm, trusted key ID, payload
   digest, and Ed25519 signature before replacing the cached catalog.
3. Validate the schema and compute effective policy status. Ignore any raw
   `downloadable` claim when metadata policy reports unavailable.
4. For direct/gated entries, download files to temporary paths, enforce HTTPS,
   exact byte size and SHA-256, then atomically promote each file. Never mirror
   gated or restricted/non-commercial sources.
5. Before an update, compare the stored source/license fingerprint. Require
   renewed user acceptance on any material change; keep the old asset until the
   new one is verified and usable.

### FastAPI / typed client

Expose a catalog snapshot and policy report through the existing typed client
boundary, not raw frontend fetches:

```text
GET /api/desktop/model-catalog
-> { catalog_version, entries[], verified_at }
```

Each entry should include `key`, `kind`, `status`, `blocked_reasons`,
`requires_user_acceptance`, hardware/storage hints, rights, and the pinned file
metadata. A download request must accept only a catalog key plus an explicit
acceptance record; the server/Tauri layer re-checks the verified catalog and
never accepts a client-supplied URL, hash, or license.

### Model Library UI

Render `status` as the primary action state: Download, Review terms, Import
manually, or Unavailable with the exact blocked reason. Keep installed state
separate from catalog availability. Show source, revision, license/rights,
storage size, hardware hints, and acceptance age. A refreshed source/license
fingerprint replaces Download with Review terms until the user accepts again.

The development fixture demonstrates these states from the current registry
shapes without including any copyrighted weight or real artifact claim.

The signed build receives the catalog trust anchor through the protected
`JINX_MODEL_CATALOG_PUBLIC_KEY` and `JINX_MODEL_CATALOG_KEY_ID` inputs.
`src-tauri/build.rs` validates the 32-byte Ed25519 key, requires its ID to
match `JINX_MODEL_CATALOG_BOOTSTRAP_KEY_ID`, and compiles the same key used by
the first-run bootstrap verifier. Missing, zero-valued, development,
malformed, or mismatched production inputs stop the build. Development keys
are available only when the unsigned workflow explicitly selects its
fixture-backed trust mode.
