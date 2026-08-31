import hashlib
import json
import stat
import tempfile
import unittest
import zipfile
from pathlib import Path

from scripts.ollama_archive_audit import (
    OllamaArchiveAuditError,
    audit_archive,
    canonical_json,
)


class OllamaArchiveAuditTests(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory(prefix="jinx-ollama-audit-")
        self.root = Path(self.tempdir.name)

    def tearDown(self):
        self.tempdir.cleanup()

    def make_archive(self, members):
        archive = self.root / "ollama-windows-amd64.zip"
        with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as bundle:
            for name, data, mode in members:
                info = zipfile.ZipInfo(name)
                info.external_attr = mode << 16
                bundle.writestr(info, data)
        return archive

    def audit(self, archive):
        payload = archive.read_bytes()
        return audit_archive(
            archive,
            expected_version="0.12.0",
            expected_archive_sha256=hashlib.sha256(payload).hexdigest(),
            expected_archive_size=len(payload),
            source_url="https://github.com/ollama/ollama/releases/download/v0.12.0/ollama-windows-amd64.zip",
        )

    def valid_archive(self):
        return self.make_archive(
            [
                ("ollama.exe", b"binary", stat.S_IFREG | 0o755),
                ("LICENSE", b"MIT license text\n", stat.S_IFREG | 0o644),
                ("THIRD-PARTY-NOTICES.txt", b"bundled notices\n", stat.S_IFREG | 0o644),
                ("lib/runtime.dll", b"runtime", stat.S_IFREG | 0o644),
            ]
        )

    def test_valid_archive_emits_hashes_and_notice_evidence(self):
        evidence = self.audit(self.valid_archive())

        self.assertEqual(evidence["schema"], "jinx.ollama-archive-audit")
        self.assertEqual(evidence["archive"]["version"], "0.12.0")
        self.assertEqual(evidence["archive"]["version_source"], "operator-supplied")
        self.assertEqual([entry["path"] for entry in evidence["inventory"]], [
            "LICENSE",
            "THIRD-PARTY-NOTICES.txt",
            "lib/runtime.dll",
            "ollama.exe",
        ])
        for entry in evidence["inventory"]:
            self.assertEqual(len(entry["sha256"]), 64)
            self.assertGreaterEqual(entry["size_bytes"], 1)
        notices = evidence["notice_evidence"]
        self.assertEqual(notices["status"], "presence-only-unreviewed")
        self.assertEqual([entry["path"] for entry in notices["license_files"]], ["LICENSE"])
        self.assertEqual([entry["path"] for entry in notices["notice_files"]], ["THIRD-PARTY-NOTICES.txt"])
        self.assertEqual(notices["rights_inference"], "none")

    def test_inventory_and_notice_order_are_canonical(self):
        evidence = self.audit(self.valid_archive())
        rendered = canonical_json(evidence)
        self.assertEqual(rendered, canonical_json(json.loads(rendered)))
        self.assertEqual(rendered, canonical_json(evidence))

    def test_archive_digest_and_size_are_bound_before_audit(self):
        archive = self.valid_archive()
        payload = archive.read_bytes()
        with self.assertRaisesRegex(OllamaArchiveAuditError, "size"):
            audit_archive(
                archive,
                expected_version="0.12.0",
                expected_archive_sha256=hashlib.sha256(payload).hexdigest(),
                expected_archive_size=len(payload) + 1,
                source_url="https://ollama.com/download/ollama-windows-amd64.zip",
            )
        with self.assertRaisesRegex(OllamaArchiveAuditError, "SHA-256"):
            audit_archive(
                archive,
                expected_version="0.12.0",
                expected_archive_sha256="0" * 64,
                expected_archive_size=len(payload),
                source_url="https://ollama.com/download/ollama-windows-amd64.zip",
            )

    def test_required_license_notice_and_binary_evidence_is_fail_closed(self):
        cases = (
            ([
                ("LICENSE", b"license", stat.S_IFREG | 0o644),
                ("THIRD-PARTY-NOTICES.txt", b"notice", stat.S_IFREG | 0o644),
            ], "ollama.exe"),
            ([
                ("ollama.exe", b"binary", stat.S_IFREG | 0o755),
                ("THIRD-PARTY-NOTICES.txt", b"notice", stat.S_IFREG | 0o644),
            ], "license file"),
            ([
                ("ollama.exe", b"binary", stat.S_IFREG | 0o755),
                ("LICENSE", b"license", stat.S_IFREG | 0o644),
            ], "notice file"),
        )
        for members, message in cases:
            with self.subTest(message=message):
                with self.assertRaisesRegex(OllamaArchiveAuditError, message):
                    self.audit(self.make_archive(members))

    def test_unsafe_and_non_regular_members_are_rejected(self):
        unsafe = self.make_archive(
            [
                ("ollama.exe", b"binary", stat.S_IFREG | 0o755),
                ("LICENSE", b"license", stat.S_IFREG | 0o644),
                ("NOTICE", b"notice", stat.S_IFREG | 0o644),
                ("../outside", b"escape", stat.S_IFREG | 0o644),
            ]
        )
        with self.assertRaisesRegex(OllamaArchiveAuditError, "unsafe archive member"):
            self.audit(unsafe)

        symlink = self.make_archive(
            [
                ("ollama.exe", b"binary", stat.S_IFREG | 0o755),
                ("LICENSE", b"license", stat.S_IFREG | 0o644),
                ("NOTICE", b"notice", stat.S_IFREG | 0o644),
                ("link", b"ollama.exe", stat.S_IFLNK | 0o777),
            ]
        )
        with self.assertRaisesRegex(OllamaArchiveAuditError, "symbolic-link"):
            self.audit(symlink)

    def test_source_url_must_be_official_https_provenance(self):
        archive = self.valid_archive()
        payload = archive.read_bytes()
        for source_url in (
            "http://github.com/ollama/ollama/releases/download/v0.12.0/ollama-windows-amd64.zip",
            "https://example.com/ollama-windows-amd64.zip",
            "https://github.com/ollama/other/releases/download/v0.12.0/ollama-windows-amd64.zip",
            "https://github.com/ollama/ollama/releases/download/v0.11.0/ollama-windows-amd64.zip",
        ):
            with self.subTest(source_url=source_url):
                with self.assertRaisesRegex(OllamaArchiveAuditError, "source_url"):
                    audit_archive(
                        archive,
                        expected_version="0.12.0",
                        expected_archive_sha256=hashlib.sha256(payload).hexdigest(),
                        expected_archive_size=len(payload),
                        source_url=source_url,
                    )


if __name__ == "__main__":
    unittest.main()
