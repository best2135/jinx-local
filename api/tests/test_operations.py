import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from api import db, image_models, video_models
from api.operations import OperationError, start_operation


class OperationResolutionTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_db_file = db._DB_FILE
        db._DB_FILE = Path(self.temp_dir.name) / "jinx-test.db"
        db.init_db()

        self.original_image_dir = image_models.IMAGE_DIR
        image_models.IMAGE_DIR = Path(self.temp_dir.name) / "images"
        image_models.IMAGE_DIR.mkdir(parents=True, exist_ok=True)

    def tearDown(self):
        db._DB_FILE = self.original_db_file
        image_models.IMAGE_DIR = self.original_image_dir
        self.temp_dir.cleanup()

    def test_unknown_operation_name_raises(self):
        with self.assertRaises(OperationError):
            start_operation("not_a_real_operation", "local", "some-id", {})

    def test_missing_input_artifact_id_raises(self):
        with self.assertRaises(OperationError):
            start_operation("upscale_image", "local", None, {})

    def test_unknown_input_artifact_raises(self):
        with self.assertRaises(OperationError):
            start_operation("upscale_image", "local", "does-not-exist", {})

    def test_wrong_kind_input_artifact_raises(self):
        gen_id = db.record_generation("local", "video", "wan22", "a dog", "clip.mp4")
        with self.assertRaises(OperationError):
            start_operation("upscale_image", "local", gen_id, {})

    def test_missing_file_on_disk_raises(self):
        gen_id = db.record_generation("local", "image", "juggernaut", "a cat", "does-not-exist.png")
        with self.assertRaises(OperationError):
            start_operation("upscale_image", "local", gen_id, {})

    @patch("api.operations.installed_models_for", return_value=[])
    def test_no_installed_model_for_capability_raises(self, _mock_installed):
        (image_models.IMAGE_DIR / "abc.png").write_bytes(b"fake-png")
        gen_id = db.record_generation("local", "image", "juggernaut", "a cat", "abc.png")
        with self.assertRaises(OperationError):
            start_operation("upscale_image", "local", gen_id, {})

    @patch("api.operations.image_models.start_upscale_job")
    def test_upscale_image_dispatches_with_parent_id(self, mock_start_upscale):
        mock_start_upscale.return_value = "job-123"
        (image_models.IMAGE_DIR / "abc.png").write_bytes(b"fake-png")
        gen_id = db.record_generation("local", "image", "juggernaut", "a cat", "abc.png")

        job_id = start_operation("upscale_image", "local", gen_id, {"model": "juggernaut"})

        self.assertEqual(job_id, "job-123")
        mock_start_upscale.assert_called_once()
        called_kwargs = mock_start_upscale.call_args.kwargs
        self.assertEqual(called_kwargs["parent_id"], gen_id)
        self.assertEqual(called_kwargs["prompt"], "a cat")

    @patch("api.operations.video_models.start_job")
    def test_image_to_video_dispatches_with_parent_id_and_operation(self, mock_start_job):
        mock_start_job.return_value = "job-456"
        (image_models.IMAGE_DIR / "abc.png").write_bytes(b"fake-png")
        gen_id = db.record_generation("local", "image", "juggernaut", "a cat", "abc.png")

        job_id = start_operation("image_to_video", "local", gen_id, {"model": "wan22_i2v", "prompt": "a cat walking"})

        self.assertEqual(job_id, "job-456")
        mock_start_job.assert_called_once()
        called_kwargs = mock_start_job.call_args.kwargs
        self.assertEqual(called_kwargs["parent_id"], gen_id)
        self.assertEqual(called_kwargs["operation"], "image_to_video")

    @patch("api.operations.video_models.start_job")
    def test_image_to_video_uses_the_source_images_model_for_prompt_enhancement(self, mock_start_job):
        # "Quick animate" (image_to_video) renders with an i2v video model,
        # but an NSFW-sourced image (e.g. wai_nsfw_illustrious) still needs
        # the uncensored enhancer for its video-prompt rewrite — that's keyed
        # off the *source image's* model, not the destination video model.
        mock_start_job.return_value = "job-456"
        (image_models.IMAGE_DIR / "abc.png").write_bytes(b"fake-png")
        gen_id = db.record_generation("local", "image", "wai_nsfw_illustrious", "a cat", "abc.png")

        start_operation("image_to_video", "local", gen_id, {"model": "wan22_i2v", "prompt": "a cat walking"})

        called_kwargs = mock_start_job.call_args.kwargs
        self.assertEqual(called_kwargs["enhancer_model_key"], "wai_nsfw_illustrious")
        self.assertEqual(mock_start_job.call_args.args[2], "wan22_i2v")

    @patch("api.operations.image_models.start_upscale_job")
    def test_falls_back_to_source_prompt_when_no_override_given(self, mock_start_upscale):
        mock_start_upscale.return_value = "job-789"
        (image_models.IMAGE_DIR / "abc.png").write_bytes(b"fake-png")
        gen_id = db.record_generation("local", "image", "juggernaut", "the original prompt", "abc.png")

        start_operation("upscale_image", "local", gen_id, {"model": "juggernaut"})

        self.assertEqual(mock_start_upscale.call_args.kwargs["prompt"], "the original prompt")


class UpscaleWorkflowGraphTests(unittest.TestCase):
    def test_upscale_workflow_returns_a_seed_and_params_snapshot(self):
        graph, params = image_models._upscale_workflow(
            "a cat", seed=42, model_key=image_models.DEFAULT_MODEL, image_name="src.png"
        )
        self.assertIsInstance(graph, dict)
        self.assertEqual(params["seed"], 42)
        for key in ("scale_by", "denoise", "steps", "cfg"):
            self.assertIn(key, params)

    def test_upscale_workflow_references_the_loaded_image_and_checkpoint_vae(self):
        graph, _params = image_models._upscale_workflow(
            "a cat", seed=1, model_key=image_models.DEFAULT_MODEL, image_name="src.png"
        )
        self.assertEqual(graph["1"]["inputs"]["image"], "src.png")
        # VAEEncode/VAEDecode must reference the checkpoint's own VAE output, not a separately loaded one.
        self.assertEqual(graph["4"]["inputs"]["vae"], ["2", 2])
        self.assertEqual(graph["8"]["inputs"]["vae"], ["2", 2])


class VideoWorkflowImageToVideoBranchTests(unittest.TestCase):
    """video_models.py's _workflow had zero test coverage before this phase
    — this covers the image-to-video (start_image) branch specifically,
    since that's what Phase 7's image_to_video operation exercises."""

    def test_workflow_wires_start_image_into_wan_image_to_video_node(self):
        graph, params = video_models._workflow(
            "a cat walking", seed=7, model_key="wan22_i2v", start_image_name="uploaded.png",
        )
        self.assertEqual(graph["0"]["inputs"]["image"], "uploaded.png")
        self.assertEqual(graph["9"]["inputs"]["start_image"], ["0", 0])
        self.assertEqual(params["seed"], 7)

    def test_workflow_omits_start_image_for_plain_text_to_video(self):
        graph, _params = video_models._workflow("a cat walking", seed=7, model_key="wan22")
        self.assertNotIn("0", graph)
        self.assertNotIn("start_image", graph["9"]["inputs"])


if __name__ == "__main__":
    unittest.main()
