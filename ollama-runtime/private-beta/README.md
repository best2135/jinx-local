# Ollama Windows runtime pin

`lock.json` is the exact upstream input for the first desktop chat runtime:
Ollama `0.12.0`, the x86-64 standalone ZIP from the official GitHub release.
It binds the release URL, immutable source commit, archive SHA-256 and byte
size, the release checksum file, and the source MIT license text.

The ZIP is intentionally not checked into Git. It is about 1.9 GB; the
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
