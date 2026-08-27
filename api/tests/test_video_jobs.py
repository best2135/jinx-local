import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from api import db, job_states, video_models


class VideoJobParamsTests(unittest.TestCase):
    """video_models.py had zero unit tests before Phase 4 — this covers just
    the params_json capture, mirroring test_image_jobs.py's shape without
    duplicating _workflow()'s own coverage."""

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_db_file = db._DB_FILE
        db._DB_FILE = Path(self.temp_dir.name) / "jinx-test.db"
        db.init_db()

        self.original_video_dir = video_models.VIDEO_DIR
        video_models.VIDEO_DIR = Path(self.temp_dir.name) / "videos"

        # start_job now always runs every prompt through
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
        video_models.VIDEO_DIR = self.original_video_dir
        self.temp_dir.cleanup()

    def _wait_for_terminal(self, job_id: str, timeout: float = 5) -> dict:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            job = db.get_job(job_id, "local")
            if job["status"] in job_states.TERMINAL_STATUSES:
                return job
            time.sleep(0.01)
        raise AssertionError("job did not reach a terminal status in time")

    def test_workflow_returns_a_seed_and_params_snapshot(self):
        graph, params = video_models._workflow("a cat", seed=123, model_key=video_models.DEFAULT_MODEL)
        self.assertIsInstance(graph, dict)
        self.assertEqual(params["seed"], 123)
        for key in ("width", "height", "steps", "cfg", "length", "fps"):
            self.assertIn(key, params)

    @patch("api.video_models._comfy_generate_video")
    def test_start_job_records_params_json_and_job_id(self, mock_generate):
        mock_generate.return_value = (b"fake-mp4", {"seed": 7, "steps": 20})

        job_id = video_models.start_job("a cat", "local", video_models.DEFAULT_MODEL)
        job = self._wait_for_terminal(job_id)

        self.assertEqual(job["status"], job_states.DONE)

        generations = db.list_generations("local")
        self.assertEqual(len(generations), 1)
        self.assertEqual(generations[0]["job_id"], job_id)
        self.assertEqual(json.loads(generations[0]["params_json"]), {"seed": 7, "steps": 20})

    def test_workflow_honors_custom_negative_prompt(self):
        graph, params = video_models._workflow(
            "a cat", seed=123, model_key=video_models.DEFAULT_MODEL, negative_prompt="jittery, low quality"
        )
        self.assertEqual(graph["8"]["inputs"]["text"], "jittery, low quality")
        self.assertEqual(params["negative_prompt"], "jittery, low quality")

    def test_workflow_preserves_explicit_empty_negative_prompt(self):
        graph, params = video_models._workflow(
            "a cat", seed=123, model_key=video_models.DEFAULT_MODEL, negative_prompt="   "
        )

        self.assertEqual(graph["8"]["inputs"]["text"], "")
        self.assertEqual(params["negative_prompt"], "")


if __name__ == "__main__":
    unittest.main()
