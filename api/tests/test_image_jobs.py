import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from api import db, image_models, job_states


class ImageJobTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_db_file = db._DB_FILE
        db._DB_FILE = Path(self.temp_dir.name) / "jinx-test.db"
        db.init_db()

        self.original_image_dir = image_models.IMAGE_DIR
        image_models.IMAGE_DIR = Path(self.temp_dir.name) / "images"

        # start_job/start_upscale_job now always run every prompt through
        # api.prompt_enhancer.enhance_prompt (local Ollama) before ComfyUI —
        # stub it to an identity pass-through so these job tests don't need
        # a real Ollama server and keep asserting on the literal prompt text.
        self._enhance_patcher = patch(
            "api.prompt_enhancer.enhance_prompt", side_effect=lambda prompt, kind, model_key=None: prompt
        )
        self._enhance_patcher.start()

    def tearDown(self):
        self._enhance_patcher.stop()
        db._DB_FILE = self.original_db_file
        image_models.IMAGE_DIR = self.original_image_dir
        self.temp_dir.cleanup()

    def _wait_for_terminal(self, job_id: str, timeout: float = 5) -> dict:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            job = db.get_job(job_id, "local")
            if job["status"] in job_states.TERMINAL_STATUSES:
                return job
            time.sleep(0.01)
        raise AssertionError("job did not reach a terminal status in time")

    @patch("api.image_models._comfy_generate")
    def test_start_job_runs_to_completion_and_records_generation(self, mock_generate):
        mock_generate.return_value = (b"\x89PNG-fake-bytes", {"seed": 1, "width": 1024, "height": 1024})

        job_id = image_models.start_job("a cat", "local", "juggernaut")
        job = self._wait_for_terminal(job_id)

        self.assertEqual(job["status"], job_states.DONE)
        self.assertEqual(job["result_file"], f"{job_id}.png")

        path = image_models.get_job_result_path(job_id, "local")
        self.assertEqual(path.read_bytes(), b"\x89PNG-fake-bytes")

        generations = db.list_generations("local")
        self.assertEqual(len(generations), 1)
        self.assertEqual(generations[0]["model"], "juggernaut")
        self.assertEqual(generations[0]["job_id"], job_id)
        self.assertEqual(json.loads(generations[0]["params_json"]), {"seed": 1, "width": 1024, "height": 1024})

    @patch("api.image_models._comfy_generate")
    def test_start_job_with_gen_id_uses_it_for_the_generation_row(self, mock_generate):
        mock_generate.return_value = (b"fake-png", {"seed": 2})

        job_id = image_models.start_job("a cat", "local", "juggernaut", gen_id="my-gen-id")
        self._wait_for_terminal(job_id)

        self.assertIsNotNone(db.get_generation("my-gen-id", "local"))

    @patch("api.image_models._comfy_generate")
    def test_start_job_with_session_id_links_the_generation_row(self, mock_generate):
        mock_generate.return_value = (b"fake-png", {"seed": 3})
        session_id = db.create_session("local")  # session_id is a real FK to chat_sessions

        job_id = image_models.start_job("a cat", "local", "juggernaut", session_id=session_id)
        self._wait_for_terminal(job_id)

        generations = db.list_generations("local")
        self.assertEqual(generations[0]["session_id"], session_id)

    @patch("api.image_models._comfy_generate")
    def test_start_job_records_failure_as_error_status(self, mock_generate):
        mock_generate.side_effect = RuntimeError("comfyui exploded")

        job_id = image_models.start_job("a cat", "local", "juggernaut")
        job = self._wait_for_terminal(job_id)

        self.assertEqual(job["status"], job_states.ERROR)
        self.assertEqual(job["error"], "comfyui exploded")
        self.assertIsNone(image_models.get_job_result_path(job_id, "local"))

    @patch("api.image_models._comfy_generate")
    def test_start_job_forwards_enhancer_kind_to_the_prompt_enhancer(self, mock_generate):
        # Chat visuals pass enhancer_kind="image_scene" for an already-authored
        # roleplay scene description; the plain /image endpoint's default
        # "image" kind must keep going through unchanged.
        mock_generate.return_value = (b"fake-png", {"seed": 4})
        captured_kinds = []
        with patch(
            "api.prompt_enhancer.enhance_prompt",
            side_effect=lambda prompt, kind, model_key=None: captured_kinds.append(kind) or prompt,
        ):
            job_id = image_models.start_job("a cat", "local", "juggernaut", enhancer_kind="image_scene")
            self._wait_for_terminal(job_id)

        self.assertEqual(captured_kinds, ["image_scene"])

    def test_start_job_falls_back_to_default_model_for_unknown_key(self):
        with patch("api.image_models._comfy_generate", return_value=(b"x", {})) as mock_generate:
            job_id = image_models.start_job("a cat", "local", "not-a-real-model")
            self._wait_for_terminal(job_id)
            mock_generate.assert_called_once()
            called_model_key = mock_generate.call_args[0][1]
            self.assertEqual(called_model_key, image_models.DEFAULT_MODEL)

    def test_get_job_result_path_is_none_until_job_is_done(self):
        job_id = db.create_job("local", "image", "juggernaut")
        self.assertIsNone(image_models.get_job_result_path(job_id, "local"))

    @patch("api.image_models._edit_comfy_generate")
    def test_start_scene_job_uses_image_to_image_when_reference_and_capability_present(self, mock_edit_generate):
        mock_edit_generate.return_value = (b"fake-png", {"seed": 5})
        with patch("api.image_models._comfy.upload_image", return_value="uploaded.png"):
            job_id = image_models.start_scene_job("a scene", "local", "juggernaut", b"reference-bytes")
            job = self._wait_for_terminal(job_id)
        self.assertEqual(job["status"], job_states.DONE)
        mock_edit_generate.assert_called_once()
        self.assertEqual(mock_edit_generate.call_args[0][0], b"reference-bytes")

    @patch("api.image_models._comfy_generate")
    def test_start_scene_job_falls_back_to_text_to_image_without_a_reference(self, mock_generate):
        mock_generate.return_value = (b"fake-png", {"seed": 6})
        job_id = image_models.start_scene_job("a scene", "local", "juggernaut", None)
        job = self._wait_for_terminal(job_id)
        self.assertEqual(job["status"], job_states.DONE)
        mock_generate.assert_called_once()

    @patch("api.image_models._comfy_generate")
    def test_start_scene_job_falls_back_to_text_to_image_for_unsupported_model(self, mock_generate):
        # flux has no "image_to_image" capability in api/models/image.json.
        self.assertNotIn("image_to_image", image_models.MODEL_CHOICES["flux"].get("capabilities", []))
        mock_generate.return_value = (b"fake-png", {"seed": 7})
        job_id = image_models.start_scene_job("a scene", "local", "flux", b"reference-bytes")
        job = self._wait_for_terminal(job_id)
        self.assertEqual(job["status"], job_states.DONE)
        mock_generate.assert_called_once()

    @patch("api.image_models._edit_comfy_generate")
    def test_start_scene_job_uses_the_reference_denoise_default_not_the_edit_denoise(self, mock_edit_generate):
        mock_edit_generate.return_value = (b"fake-png", {"seed": 8})
        with patch("api.image_models._comfy.upload_image", return_value="uploaded.png"):
            job_id = image_models.start_scene_job("a scene", "local", "juggernaut", b"reference-bytes")
            self._wait_for_terminal(job_id)
        self.assertEqual(mock_edit_generate.call_args.kwargs["denoise"], image_models._REFERENCE_DENOISE_DEFAULT)
        self.assertNotEqual(image_models._REFERENCE_DENOISE_DEFAULT, image_models._EDIT_DENOISE)

    @patch("api.image_models._edit_comfy_generate")
    def test_start_scene_job_honors_a_per_model_reference_denoise_override(self, mock_edit_generate):
        mock_edit_generate.return_value = (b"fake-png", {"seed": 9})
        overridden = dict(image_models.MODEL_CHOICES["juggernaut"], reference_denoise=0.33)
        with (
            patch.dict(image_models.MODEL_CHOICES, {"juggernaut": overridden}),
            patch("api.image_models._comfy.upload_image", return_value="uploaded.png"),
        ):
            job_id = image_models.start_scene_job("a scene", "local", "juggernaut", b"reference-bytes")
            self._wait_for_terminal(job_id)
        self.assertEqual(mock_edit_generate.call_args.kwargs["denoise"], 0.33)

    @patch("api.image_models._edit_comfy_generate")
    def test_start_scene_job_uses_the_image_scene_enhancer_kind(self, mock_edit_generate):
        mock_edit_generate.return_value = (b"fake-png", {"seed": 10})
        captured_kinds = []
        with (
            patch("api.image_models._comfy.upload_image", return_value="uploaded.png"),
            patch(
                "api.prompt_enhancer.enhance_prompt",
                side_effect=lambda prompt, kind, model_key=None: captured_kinds.append(kind) or prompt,
            ),
        ):
            job_id = image_models.start_scene_job("a scene", "local", "juggernaut", b"reference-bytes")
            self._wait_for_terminal(job_id)
        self.assertEqual(captured_kinds, ["image_scene"])

    @patch("api.image_models._edit_comfy_generate")
    def test_start_scene_job_persists_reference_status_in_generation_provenance(self, mock_edit_generate):
        mock_edit_generate.return_value = (b"fake-png", {"seed": 11})
        with patch("api.image_models._comfy.upload_image", return_value="uploaded.png"):
            job_id = image_models.start_scene_job(
                "a scene", "local", "juggernaut", b"reference-bytes",
                params_extra={"reference_status": "continuing_from_latest_image"},
            )
            job = self._wait_for_terminal(job_id)
        self.assertEqual(job["status"], job_states.DONE)
        generations = db.list_generations("local")
        self.assertEqual(json.loads(generations[0]["params_json"])["reference_status"], "continuing_from_latest_image")
        self.assertEqual(generations[0]["operation"], "chat_scene")

    def test_get_generation_image_bytes_returns_none_for_unknown_generation(self):
        self.assertIsNone(image_models.get_generation_image_bytes("does-not-exist", "local"))

    def test_get_generation_image_bytes_returns_none_when_file_is_missing(self):
        gen_id = db.record_generation("local", "image", "juggernaut", "a cat", "missing.png")
        self.assertIsNone(image_models.get_generation_image_bytes(gen_id, "local"))

    def test_get_generation_image_bytes_reads_the_file_when_present(self):
        image_models.IMAGE_DIR.mkdir(parents=True, exist_ok=True)
        gen_id = db.record_generation("local", "image", "juggernaut", "a cat", "present.png")
        (image_models.IMAGE_DIR / "present.png").write_bytes(b"real-bytes")
        self.assertEqual(image_models.get_generation_image_bytes(gen_id, "local"), b"real-bytes")

    @patch("api.image_models._comfy")
    def test_cancel_requested_stops_the_job_and_cancels_the_comfy_prompt(self, mock_comfy):
        # Regression test: _comfy_generate must actually check cancellation
        # (via `job_id`/`on_tick`, mirroring video_models.py) — an earlier
        # version of this job conversion wired the generic
        # POST /jobs/{id}/cancel endpoint up to a UI Cancel button without
        # ever threading job_id into image_models' own poll loop, so
        # cancelling an image job silently did nothing and it ran to
        # completion anyway. Confirmed via a real ComfyUI smoke test, not
        # just reasoned about.
        mock_comfy.submit_workflow.return_value = "prompt-123"
        mock_comfy.poll_history.return_value = None  # on_tick signalled cancellation

        job_id = db.create_job("local", "image", "juggernaut")
        db.request_job_cancel(job_id, "local")

        with self.assertRaises(job_states.JobCancelledError):
            image_models._comfy_generate("a cat", "juggernaut", job_id=job_id)

        mock_comfy.interrupt.assert_called_once()
        mock_comfy.dequeue.assert_called_once_with("prompt-123")
        mock_comfy.free.assert_called_once()

        poll_call = mock_comfy.poll_history.call_args
        self.assertTrue(poll_call.kwargs["on_tick"]())

    def test_workflow_and_job_honors_custom_negative_prompt(self):
        graph, params = image_models._workflow("a hero", 1234, "juggernaut", negative_prompt="bad hands, artifacts")
        self.assertEqual(graph["7"]["inputs"]["text"], "bad hands, artifacts")
        self.assertEqual(params["negative_prompt"], "bad hands, artifacts")

    def test_workflow_preserves_explicit_empty_negative_prompt(self):
        graph, params = image_models._workflow("a hero", 1234, "juggernaut", negative_prompt="   ")

        self.assertEqual(graph["7"]["inputs"]["text"], "")
        self.assertEqual(params["negative_prompt"], "")


if __name__ == "__main__":
    unittest.main()
