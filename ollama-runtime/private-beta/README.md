# Ollama Windows runtime pin

`lock.json` is the exact upstream input for the first desktop chat runtime:
Ollama `0.33.2`, the x86-64 standalone ZIP from the official GitHub release,
published from source commit
`f96e7aa0513b9973a0ccc71be414c2ecb9d65b1a`. It binds the release URL,
immutable source commit, archive SHA-256 and byte size, the release checksum
file, and the source MIT license text.

The locked ZIP is 1,460,134,793 bytes with SHA-256
`2439cbea65310b1aadf7d8fc41d7faf5d033f920d42e00a476c58bf9bff6950e`. Its
1,472-byte `sha256sum.txt` has SHA-256
`dd6bd75add32357ccc62585bfe04c899dd10d28b23dec8d99330a8bc1272ed25`.

The ZIP is intentionally not checked into Git. It is about 1.5 GB; the
Windows CI publisher downloads it on a `windows-2022` runner, verifies the
release checksum and exact bytes, audits every ZIP member, verifies the pinned
license text, and atomically stages the archive with its evidence. Local tests
use small synthetic archives and never fetch the runtime.

The upstream standalone ZIP contains no license or third-party notice members.
The staged runtime therefore keeps the source `LICENSE.txt` beside the exact
archive and records `notice_status: not-present-in-archive` with
`rights_inference: none`. This is explicit provenance, not a claim that the
Ollama archive's bundled GPU and VC runtime dependencies have been cleared for
redistribution; a release-compliance review must resolve those obligations
before Jinx mirrors or embeds the bytes.

Validate the lock without downloading anything:

```bash
python scripts/ollama_runtime.py validate ollama-runtime/private-beta/lock.json
```

The desktop runtime manager should use the lock's official URL and independently
verify the archive's size and SHA-256 before extraction or process launch.
