# Desktop update manifests

This directory defines the signed update-channel contract for the Windows
desktop. An index contains release metadata only; it never contains an
installer, runtime, or model bytes. Stable is the default channel. Beta is
available only after an explicit user opt-in and an explicit channel-change
confirmation.

## Contract

`scripts/update_manifest.py` validates a strict JSON payload with schema
`jinx.update-channel-index` and these top-level fields:

- `channels` declares Stable and Beta policy and references every entry exactly
  once.
- `entries` is sorted by channel and semantic application version. Each entry
  has an `entry_id`, `release_set_id`, installer, signed runtime-manifest
  artifact, signed model-catalog artifact, database migration compatibility,
  rollback requirements, release-notes URL, and rollout flags.
- Every installer/runtime/catalog artifact includes a URL, positive byte size,
  lowercase SHA-256, exact release-set binding, key identity where applicable,
  and source/license provenance. `example-only` provenance and `.invalid` URLs
  are accepted only with `--development`.
- `requires_restart` is always true. A database schema change requires a
  pre-migration snapshot, and the rollback record requires retaining the
  previous runtime and proving the minimum readable app/runtime/schema
  versions.

The envelope has exactly the same six-field shape as the runtime-manifest and
model-catalog envelopes, but it is verified with a separately trusted public
key. The downloaded envelope cannot supply or rotate its own trust key:

```json
{
  "algorithm": "Ed25519",
  "envelope_version": 1,
  "key_id": "updates-2026",
  "payload_sha256": "<sha256 of canonical payload>",
  "payload": {"...": "update index"},
  "signature": "<unpadded base64url Ed25519 signature>"
}
```

Canonical JSON is compact UTF-8 JSON with sorted object keys, ASCII escaping,
no floating-point values, and schema-defined array order. Unknown fields,
duplicate keys, insecure URLs, unsafe filenames, invalid hashes/sizes/versions,
unbound release-set artifacts, and unsigned/tampered inputs are rejected.

## Commands

Validate a release index (production provenance is required):

```bash
python scripts/update_manifest.py validate release-index.json
```

Sign with a protected key kept outside the repository or CI logs:

```bash
python scripts/update_manifest.py sign release-index.json \
  --private-key /secure/update-signing-key.pem \
  --key-id updates-2026 \
  --output update-envelope.json
```

Verify against a release-approved public key:

```bash
python scripts/update_manifest.py verify update-envelope.json \
  --public-key /secure/update-signing-public-key.pem \
  --key-id updates-2026 \
  --client-version 0.1.0
```

Plan an update from a strict local state file. The command prints a decision
only; it does not download, install, migrate, delete, or rewrite anything:

```bash
python scripts/update_manifest.py plan update-envelope.json \
  --public-key /secure/update-signing-public-key.pem \
  --key-id updates-2026 \
  --state installed-state.json \
  --rollout-bucket 17
```

The state object requires `channel`, `app_version`,
`runtime_manifest_version`, `catalog_version`, and `db_schema_version`. It may
also include `beta_opt_in`, `active_jobs`, `active_transfers`,
`pre_migration_snapshot_schema`, and `previous_runtime_available`; omitted
booleans default to false. The planner output is a deterministic object with
`action`, `reason`, `channel`, `entry_id`, `app_version`, `release_set_id`,
`mandatory`, and `requires_restart` fields (nullable release fields are used
for refusals).

The possible `action` values are `download`, `wait-for-restart`,
`snapshot-required`, `refuse`, and `rollback`. A rollback plan is explicit:

```bash
python scripts/update_manifest.py rollback update-envelope.json \
  --public-key /secure/update-signing-public-key.pem \
  --key-id updates-2026 \
  --state failed-update-state.json \
  --entry-id stable-0.1.1
```

## Tauri integration contract

The future Rust verifier should reproduce these rules at the trust boundary:

1. Parse strict JSON, rejecting duplicate keys and unknown fields. Require
   envelope version 1 and Ed25519.
2. Resolve `key_id` through an embedded release-approved update-key allow-list;
   never trust a key or key rotation supplied by the index.
3. Canonicalize the payload with sorted object keys, compact separators, ASCII
   escaping, and UTF-8. Check `payload_sha256`, then verify the Ed25519
   signature over those exact bytes.
4. Validate the index and select only the installed channel. Stable is the
   default. Selecting Beta requires persisted opt-in plus explicit confirmation;
   never silently switch channels. Reject entries that are not newer than the
   installed application, or whose installer/runtime/catalog `release_set_id`
   values disagree.
5. Stream-download each selected artifact to a temporary path and verify its
   HTTPS URL, exact size, and SHA-256 before atomic promotion. Verify the
   runtime-manifest and model-catalog signatures with their own trust keys;
   this update envelope only binds their expected IDs, versions, hashes, and
   sizes.
6. Before a schema-changing install, require a snapshot of the exact current
   schema. If jobs or transfers are active, return `wait-for-restart` and do
   not install. Keep the previous runtime until the new startup handshake
   succeeds.
7. On failure, use `plan_rollback`-equivalent checks: active work still waits;
   a missing snapshot, missing previous runtime, or incompatible minimum
   readable versions returns `refuse`; only a proven compatible rollback may
   be started. The Tauri layer performs the actual restore and migration
   recovery outside this pure planner.

## Development fixture

`development/index.json` and its signed `envelope.json` use an intentionally
development-only public key, `.invalid` URLs, one-byte placeholder sizes, and
`example-only` provenance. There is no installer, runtime, catalog, or model
file in this repository. The fixture demonstrates parser and planner behavior;
it is not a release, a trust anchor, or an artifact audit.

The desktop shell compiles the update trust anchor from the protected
`JINX_UPDATE_PUBLIC_KEY` and `JINX_UPDATE_KEY_ID` inputs. Runtime-manifest and
model-catalog anchors are compiled in the same generated trust module, so an
update set cannot select a different component key map. Production builds
reject missing, zero-valued, malformed, development, or mismatched key
inputs. Rotation remains bounded to the one explicitly supplied key ID per
trust domain; changing it requires a new protected build and matching signed
envelopes. The unsigned verification workflow opts into development fixtures
explicitly and is not a release artifact.
