import json
import unittest
import urllib.error
from unittest.mock import MagicMock, patch

import requests

from api.providers import ProviderConfigurationError, ProviderTimeoutError, ProviderUnavailableError
from api.providers.comfyui import ComfyUIProvider
from api.providers.ollama import OllamaProvider


def _ok_response(json_body=None, content=b""):
    res = MagicMock()
    res.raise_for_status = MagicMock()
    res.json = MagicMock(return_value=json_body or {})
    res.content = content
    return res


class ComfyUIProviderTests(unittest.TestCase):
    def setUp(self):
        self.provider = ComfyUIProvider(base_url="http://comfy.test", client_id="test-client")

    @patch("api.providers.comfyui.requests.post")
    def test_submit_workflow_returns_prompt_id(self, mock_post):
        mock_post.return_value = _ok_response({"prompt_id": "abc123"})

        prompt_id = self.provider.submit_workflow({"1": {"class_type": "X"}})

        self.assertEqual(prompt_id, "abc123")
        called_url, called_kwargs = mock_post.call_args
        self.assertEqual(called_url[0], "http://comfy.test/prompt")
        self.assertEqual(called_kwargs["json"]["client_id"], "test-client")

    @patch("api.providers.comfyui.requests.post")
    def test_submit_workflow_translates_connection_failure(self, mock_post):
        mock_post.side_effect = requests.ConnectionError("refused")

        with self.assertRaises(ProviderUnavailableError):
            self.provider.submit_workflow({})

    @patch("api.providers.comfyui.requests.get")
    def test_require_nodes_accepts_installed_nodes(self, mock_get):
        mock_get.return_value = _ok_response({"CreateHookLora": {}, "SolidMask": {}})

        self.provider.require_nodes({"CreateHookLora", "SolidMask"})

        mock_get.assert_called_once_with("http://comfy.test/object_info", timeout=10)

    @patch("api.providers.comfyui.requests.get")
    def test_require_nodes_reports_missing_nodes(self, mock_get):
        mock_get.return_value = _ok_response({"SolidMask": {}})

        with self.assertRaisesRegex(ProviderConfigurationError, "CreateHookLora"):
            self.provider.require_nodes({"CreateHookLora", "SolidMask"})

    @patch("api.providers.comfyui.requests.get")
    def test_require_nodes_skips_network_when_no_optional_nodes_are_needed(self, mock_get):
        self.provider.require_nodes(frozenset())

        mock_get.assert_not_called()

    @patch("api.providers.comfyui.requests.get")
    def test_poll_history_returns_entry_once_present(self, mock_get):
        mock_get.side_effect = [
            _ok_response({}),  # not present yet
            _ok_response({"abc123": {"outputs": {"9": {"images": [{}]}}}}),
        ]

        history = self.provider.poll_history("abc123", timeout=5, poll_interval=0)

        self.assertEqual(history, {"outputs": {"9": {"images": [{}]}}})
        self.assertEqual(mock_get.call_count, 2)

    @patch("api.providers.comfyui.requests.get")
    def test_poll_history_raises_provider_timeout_error(self, mock_get):
        mock_get.return_value = _ok_response({})

        with self.assertRaises(ProviderTimeoutError):
            self.provider.poll_history("abc123", timeout=0, poll_interval=0)

    def test_provider_timeout_error_is_also_a_builtin_timeout_error(self):
        # api/main.py's `/image` route (and its chat-visuals equivalents)
        # catch bare `TimeoutError` to return a 504 — this must keep working
        # without those call sites needing to learn a new exception type.
        self.assertTrue(issubclass(ProviderTimeoutError, TimeoutError))

    @patch("api.providers.comfyui.requests.get")
    def test_poll_history_stops_early_without_raising_when_on_tick_signals(self, mock_get):
        mock_get.return_value = _ok_response({})  # never actually present

        history = self.provider.poll_history("abc123", timeout=5, poll_interval=0, on_tick=lambda: True)

        self.assertIsNone(history)
        mock_get.assert_not_called()

    @patch("api.providers.comfyui.requests.get")
    def test_fetch_output_bytes_returns_content(self, mock_get):
        mock_get.return_value = _ok_response(content=b"\x89PNG")

        data = self.provider.fetch_output_bytes("out.png", "", "output")

        self.assertEqual(data, b"\x89PNG")

    @patch("api.providers.comfyui.requests.post")
    def test_upload_image_returns_uploaded_name(self, mock_post):
        mock_post.return_value = _ok_response({"name": "jinxweb-start.png"})

        name = self.provider.upload_image(b"fake-png-bytes")

        self.assertEqual(name, "jinxweb-start.png")

    @patch("api.providers.comfyui.requests.post")
    def test_interrupt_dequeue_free_are_best_effort_and_never_raise(self, mock_post):
        mock_post.side_effect = requests.ConnectionError("refused")

        self.provider.interrupt()
        self.provider.dequeue("abc123")
        self.provider.free()  # no exception raised despite every call failing


class OllamaProviderTests(unittest.TestCase):
    def setUp(self):
        self.provider = OllamaProvider()

    @patch("api.providers.ollama.llm._call_local")
    def test_chat_delegates_to_call_local(self, mock_call_local):
        mock_call_local.return_value = "hello"

        reply = self.provider.chat([], "hi", "system", "some-model")

        self.assertEqual(reply, "hello")
        mock_call_local.assert_called_once_with([], "hi", "system", "some-model")

    @patch("api.providers.ollama.llm._call_local")
    def test_chat_translates_url_error(self, mock_call_local):
        mock_call_local.side_effect = urllib.error.URLError("connection refused")

        with self.assertRaises(ProviderUnavailableError):
            self.provider.chat([], "hi", "system", "some-model")

    @patch("api.providers.ollama.requests.post")
    def test_pull_yields_progress_objects(self, mock_post):
        lines = [
            json.dumps({"status": "pulling manifest"}).encode(),
            json.dumps({"status": "downloading", "completed": 50, "total": 100}).encode(),
        ]
        res = MagicMock()
        res.raise_for_status = MagicMock()
        res.iter_lines = MagicMock(return_value=iter(lines))
        res.__enter__ = MagicMock(return_value=res)
        res.__exit__ = MagicMock(return_value=False)
        mock_post.return_value = res

        events = list(self.provider.pull("llama3.2:1b"))

        self.assertEqual(events, [{"status": "pulling manifest"}, {"status": "downloading", "completed": 50, "total": 100}])

    @patch("api.providers.ollama.requests.post")
    def test_pull_raises_runtime_error_on_in_stream_error(self, mock_post):
        res = MagicMock()
        res.raise_for_status = MagicMock()
        res.iter_lines = MagicMock(return_value=iter([json.dumps({"error": "model not found"}).encode()]))
        res.__enter__ = MagicMock(return_value=res)
        res.__exit__ = MagicMock(return_value=False)
        mock_post.return_value = res

        with self.assertRaises(RuntimeError):
            list(self.provider.pull("does-not-exist"))

    @patch("api.providers.ollama.requests.post")
    def test_pull_translates_connection_failure(self, mock_post):
        mock_post.side_effect = requests.ConnectionError("refused")

        with self.assertRaises(ProviderUnavailableError):
            list(self.provider.pull("llama3.2:1b"))

    @patch("api.providers.ollama.requests.get")
    def test_tags_reads_supported_model_registry(self, mock_get):
        mock_get.return_value = _ok_response({"models": [{"name": "qwen3.5:9b", "digest": "a" * 64}]})

        models = self.provider.tags()

        self.assertEqual(models[0]["name"], "qwen3.5:9b")
        mock_get.assert_called_once_with("http://localhost:11434/api/tags", timeout=5)

    @patch("api.providers.ollama.requests.post")
    def test_show_reads_supported_model_metadata(self, mock_post):
        mock_post.return_value = _ok_response({"details": {"family": "qwen"}, "capabilities": ["completion"]})

        metadata = self.provider.show("qwen3.5:9b")

        self.assertEqual(metadata["details"]["family"], "qwen")
        mock_post.assert_called_once_with(
            "http://localhost:11434/api/show",
            json={"model": "qwen3.5:9b", "verbose": False},
            timeout=10,
        )

    @patch("api.providers.ollama.requests.delete")
    def test_delete_uses_supported_model_delete_endpoint(self, mock_delete):
        mock_delete.return_value = _ok_response()

        self.provider.delete("qwen3.5:9b")

        mock_delete.assert_called_once_with(
            "http://localhost:11434/api/delete",
            json={"model": "qwen3.5:9b"},
            timeout=30,
        )


if __name__ == "__main__":
    unittest.main()
