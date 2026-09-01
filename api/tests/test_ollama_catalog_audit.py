import copy
import hashlib
import json
import unittest
from pathlib import Path
from urllib.parse import urlparse

from scripts.model_catalog import catalog_report, hydrate_ollama_catalog, load_json
from scripts.ollama_catalog_audit import OllamaCatalogAuditError, audit_ollama_model, canonical_json

ROOT = Path(__file__).resolve().parents[2]
RELEASE_CATALOG = ROOT / "desktop-private-beta-release" / "catalog.json"


class _Response:
    def __init__(self, body: bytes):
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, _type, _value, _traceback):
        return False

    def read(self, _limit: int) -> bytes:
        return self.body


class _FakeOllama:
    def __init__(self, model: str = "qwen3.5:9b"):
        self.model = model
        self.manifest = {
            "schemaVersion": 2,
            "mediaType": "application/vnd.docker.distribution.manifest.v2+json",
            "config": {
                "mediaType": "application/vnd.docker.container.image.v1+json",
                "digest": f"sha256:{'a' * 64}",
                "size": 7,
            },
            "layers": [
                {
                    "mediaType": "application/vnd.ollama.image.model",
                    "digest": f"sha256:{'b' * 64}",
                    "size": 100,
                },
                {
                    "mediaType": "application/vnd.ollama.image.template",
                    "digest": f"sha256:{'c' * 64}",
                    "size": 11,
                },
                {
                    "mediaType": "application/vnd.ollama.image.license",
                    "digest": f"sha256:{'d' * 64}",
                    "size": 4,
                },
                {
                    "mediaType": "application/vnd.ollama.image.params",
                    "digest": f"sha256:{'e' * 64}",
                    "size": 2,
                },
            ],
        }
        self.manifest_bytes = canonical_json(self.manifest)
        self.digest = hashlib.sha256(self.manifest_bytes).hexdigest()
        self.size = 124
        self.tags = {
            "models": [
                {
                    "name": self.model,
                    "model": self.model,
                    "digest": self.digest,
                    "size": self.size,
                }
            ]
        }
        self.show = {
            "details": {
                "parent_model": "",
                "family": "qwen3",
                "families": ["qwen3"],
                "format": "gguf",
                "parameter_size": "4.02B",
                "quantization_level": "Q4_K_M",
            },
            "capabilities": ["thinking", "tools", "completion"],
        }

    def opener(self, request, timeout):
        del timeout
        path = urlparse(request.full_url).path
        if path == "/api/tags":
            return _Response(json.dumps(self.tags).encode("utf-8"))
        if path == "/api/show":
            self.assertEqual(request.get_method(), "POST")
            self.assertEqual(
                json.loads(request.data.decode("utf-8")),
                {"model": self.model, "verbose": False},
            )
            return _Response(json.dumps(self.show).encode("utf-8"))
        repository, tag = self.model.rsplit(":", 1)
        expected_manifest_path = f"/v2/library/{repository}/manifests/{tag}"
        if path == expected_manifest_path:
            self.assertEqual(request.get_method(), "GET")
            return _Response(self.manifest_bytes)
        raise AssertionError(f"unexpected audit request: {request.full_url}")

    def assertEqual(self, left, right):
        if left != right:
            raise AssertionError(f"{left!r} != {right!r}")


class OllamaCatalogAuditTests(unittest.TestCase):
    def test_release_catalog_uses_one_exact_chat_starter_identity(self):
        catalog = load_json(RELEASE_CATALOG)
        entry = next(item for item in catalog["entries"] if item["key"] == "qwen3.5:9b")
        self.assertEqual(entry["kind"], "chat")
        self.assertEqual(entry["provider_identity"]["model"], entry["key"])
        self.assertEqual(entry["source"]["revision"], entry["provider_identity"]["manifest_sha256"])
        self.assertEqual(entry["storage"]["download_size_bytes"], entry["provider_identity"]["size_bytes"])
        report = next(item for item in catalog_report(catalog).entries if item.key == entry["key"])
        self.assertEqual(report.status, "downloadable")

    def test_audit_captures_local_identity_and_every_registry_layer(self):
        fake = _FakeOllama()
        evidence = audit_ollama_model("qwen3.5:9b", opener=fake.opener)

        self.assertEqual(evidence["provider_identity"]["manifest_sha256"], fake.digest)
        self.assertEqual(evidence["provider_identity"]["size_bytes"], fake.size)
        self.assertEqual(
            [layer["id"] for layer in evidence["provider_identity"]["layers"]],
            ["license", "model", "params", "template"],
        )
        self.assertEqual(evidence["registry"]["config"]["size_bytes"], 7)
        self.assertTrue(evidence["verification"]["local_manifest_matches_registry"])

    def test_audit_fails_when_model_is_not_already_pulled(self):
        fake = _FakeOllama()
        fake.tags["models"] = []
        with self.assertRaisesRegex(OllamaCatalogAuditError, "not installed"):
            audit_ollama_model("qwen3.5:9b", opener=fake.opener)

    def test_audit_fails_when_local_size_does_not_match_registry_layers(self):
        fake = _FakeOllama()
        fake.tags["models"][0]["size"] += 1
        with self.assertRaisesRegex(OllamaCatalogAuditError, "size does not match"):
            audit_ollama_model("qwen3.5:9b", opener=fake.opener)

    def test_hydration_preserves_input_and_produces_downloadable_payload(self):
        fake = _FakeOllama("qwen3.5:9b")
        template = load_json(RELEASE_CATALOG)
        qwen = next(item for item in template["entries"] if item["key"] == "qwen3.5:9b")
        qwen["source"]["revision"] = fake.digest
        original = copy.deepcopy(template)
        evidence = audit_ollama_model("qwen3.5:9b", opener=fake.opener)
        hydrated = hydrate_ollama_catalog(template, "qwen3.5:9b", evidence)

        entry = next(item for item in hydrated["entries"] if item["key"] == "qwen3.5:9b")
        self.assertEqual(entry["provider_identity"]["size_bytes"], fake.size)
        self.assertEqual(entry["storage"]["download_size_bytes"], fake.size)
        self.assertEqual(entry["source"]["revision"], fake.digest)
        report = next(item for item in catalog_report(hydrated).entries if item.key == "qwen3.5:9b")
        self.assertEqual(report.status, "downloadable")
        self.assertEqual(template, original)


if __name__ == "__main__":
    unittest.main()
