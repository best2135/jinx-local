# Runtime-manifest conformance vectors

`vectors.json` is a small, dependency-free test-vector index for the future
Tauri verifier. Each vector resolves its `envelope` and `public_key` relative
to this directory, optionally applies the declared JSON mutation to a deep
copy of the envelope, and invokes the verifier with the declared target. The
`expected.outcome` must be either `accept` or `reject`; `expected.reason` names
the required failure boundary.

The vectors cover:

- `valid` — accepts the signed development envelope and its tracked public key;
- `tampered-payload` — changes a signed payload field while retaining its
  original digest/signature and must reject at the payload-digest check;
- `wrong-key` — uses a different public-only key and must reject signature
  verification; and
- `incompatible-client` — uses client `0.2.0` outside the manifest's
  `0.1.0`–`0.1.99` range and must reject compatibility.

These are cryptographic/schema vectors, not release artifacts. Every vector
uses the development envelope, whose URLs and provenance are `example-only`;
no artifact files are included or claimed to be audited. The only key material
is public `.pub` data. The `allow_development` flag is explicit and must not be
carried into a production trust policy.

The Tauri verifier should resolve paths, load strict JSON, apply only the named
mutation for the tamper vector, map `key_id` to an embedded trusted key, and
assert the expected result. It should not download any URL while running these
vectors.
