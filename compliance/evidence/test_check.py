from __future__ import annotations

import copy
import json
import subprocess
import sys
import unittest
from pathlib import Path

from compliance.evidence.check import check_document, load_document, render_report


ROOT = Path(__file__).resolve().parents[2]
EVIDENCE = ROOT / "compliance" / "evidence" / "runtime-evidence.json"
CHECKER = ROOT / "compliance" / "evidence" / "check.py"


class RuntimeEvidenceCheckerTests(unittest.TestCase):
    def test_checked_in_evidence_is_explicitly_blocked(self) -> None:
        report = check_document(load_document(EVIDENCE))
        self.assertEqual(report["outcome"], "blocked")
        self.assertGreater(report["blocker_count"], 0)
        blockers = {(item["id"], item["code"]) for item in report["blockers"]}
        self.assertIn(("comfyui-runtime", "comfyui-source-bundle-missing"), blockers)
        self.assertIn(("ffmpeg-bundled-by-pyav", "ffmpeg-buildconf-missing"), blockers)
        self.assertIn(("ollama-standalone", "ollama-version-unpinned"), blockers)

    def test_incomplete_artifact_cannot_pass_when_other_fields_are_complete(self) -> None:
        document = load_document(EVIDENCE)
        record = copy.deepcopy(document["records"][0])
        record["blockers"] = []
        record["audit_status"] = "audited"
        record["source_revision"] = "release-immutable"
        record["source_revision_immutable"] = True
        record["redistribution_evidence"]["status"] = "verified"
        record["required_notices"]["status"] = "included"
        record["source_offer"]["required"] = False
        record["buildconf"]["required"] = False
        record["artifact"]["present"] = True
        record["artifact"]["exact_version"] = True
        record["artifact"]["hash_verified"] = True
        record["artifact"]["size_bytes"] = 42
        record["artifact"]["size_verified"] = True
        record["artifact"]["exact_binary_audited"] = True
        report = check_document({**document, "records": [record]})
        self.assertEqual(report["outcome"], "blocked")
        self.assertIn(
            {"id": "backend-python-wheels", "code": "artifact-hash-missing"},
            report["blockers"],
        )

    def test_report_serialization_is_deterministic(self) -> None:
        document = load_document(EVIDENCE)
        first = render_report(check_document(document))
        second = render_report(check_document(json.loads(json.dumps(document))))
        self.assertEqual(first, second)

    def test_cli_returns_nonzero_for_incomplete_evidence(self) -> None:
        result = subprocess.run(
            [sys.executable, str(CHECKER), str(EVIDENCE)],
            check=False,
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 1, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["outcome"], "blocked")
        self.assertGreater(report["blocker_count"], 0)


if __name__ == "__main__":
    unittest.main()
