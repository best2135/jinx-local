"""api.main._render_chat_image — the shared render path every in-chat image
source (roleplay/chat visuals, the Generate scene button, and an explicit
direct generate/edit request) funnels through, and where the chat's visual
reference (api/visual_reference.py) gets updated on success."""
import pathlib
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

from api import db, main


class _IsolatedDatabaseMixin:
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(prefix="jinx-render-chat-image-")
        self.original_db_file = db._DB_FILE
        db._DB_FILE = pathlib.Path(self.temp_dir.name) / "jinx-test.db"
        db.init_db()

    def tearDown(self):
        db._DB_FILE = self.original_db_file
        self.temp_dir.cleanup()


class RenderChatImageReferenceTests(_IsolatedDatabaseMixin, unittest.IsolatedAsyncioTestCase):
    async def test_scene_render_resolves_and_records_the_visual_reference(self):
        character = {"id": "character-1", "user_id": "local-user"}
        resolved = main.visual_reference.ResolvedReference(
            image_bytes=b"portrait-bytes", status="using_character_portrait", message="Using the character portrait as a reference."
        )
        with (
            patch("api.main.chat_store.get_visual_reference", AsyncMock(return_value=None)),
            patch("api.main.visual_reference.resolve_reference", return_value=resolved) as resolve,
            patch("api.main.image_models.start_scene_job", return_value="job-1") as start_scene,
            patch("api.main._await_image_job", AsyncMock(return_value=b"\x89PNG-fake")),
            patch("api.main.chat_store.set_visual_reference", AsyncMock(return_value=True)) as set_reference,
        ):
            response, attachment = await main._render_chat_image(
                "local-user",
                "a lantern-lit room",
                "juggernaut",
                "session-1",
                prompt_kind="image_scene",
                operation="chat_scene",
                use_visual_reference=True,
                character=character,
            )

        resolve.assert_called_once_with("local-user", character, None)
        start_scene.assert_called_once()
        self.assertEqual(start_scene.call_args[0][3], b"portrait-bytes")  # reference_bytes positional arg

        set_reference.assert_awaited_once()
        session_id, user_id, reference = set_reference.await_args.args
        self.assertEqual(session_id, "session-1")
        self.assertEqual(user_id, "local-user")
        self.assertEqual(reference["type"], "generated_image")
        self.assertEqual(reference["generation_id"], response.generation_id)
        self.assertEqual(reference["character_id"], "character-1")
        self.assertEqual(reference["method"], "chat_scene")

        self.assertEqual(response.reference_status, "using_character_portrait")
        self.assertEqual(attachment.reference_status, "using_character_portrait")
        self.assertEqual(attachment.source, "chat_scene")
        # juggernaut supports image_to_image and a reference was resolved —
        # the reported mode must reflect the workflow actually used, not the
        # "text-to-image" default no scene caller ever overrides.
        self.assertEqual(response.mode, "image-to-image")
        self.assertEqual(attachment.mode, "image-to-image")

    async def test_scene_render_reports_text_to_image_when_model_cannot_use_a_reference(self):
        resolved = main.visual_reference.ResolvedReference(
            image_bytes=b"portrait-bytes", status="using_character_portrait", message="Using the character portrait as a reference."
        )
        with (
            patch("api.main.chat_store.get_visual_reference", AsyncMock(return_value=None)),
            patch("api.main.visual_reference.resolve_reference", return_value=resolved),
            patch("api.main.image_models.start_scene_job", return_value="job-1b"),
            patch("api.main._await_image_job", AsyncMock(return_value=b"\x89PNG-fake")),
            patch("api.main.chat_store.set_visual_reference", AsyncMock(return_value=True)),
        ):
            # flux has no image_to_image capability in api/models/image.json
            # — start_scene_job would fall back to text-to-image internally,
            # and the reported mode must match that, not the reference bytes.
            response, attachment = await main._render_chat_image(
                "local-user",
                "a lantern-lit room",
                "flux",
                "session-1",
                use_visual_reference=True,
                operation="chat_scene",
            )

        self.assertEqual(response.mode, "text-to-image")
        self.assertEqual(attachment.mode, "text-to-image")
        # A reference was resolved (portrait bytes exist), but flux can't use
        # it — the reported status must say so, not claim "using_character_portrait"
        # when the render is actually falling back to plain text-to-image.
        self.assertEqual(response.reference_status, "model_unsupported")
        self.assertEqual(attachment.reference_status, "model_unsupported")
        self.assertEqual(response.reference_message, main.visual_reference.STATUS_MESSAGES["model_unsupported"])

    async def test_direct_generate_replaces_a_previous_reference_on_success(self):
        # "Normal image generation" (an explicit in-chat request) never
        # consults the reference for *generation*, but a successful result
        # still becomes the new latest reference.
        with (
            patch("api.main.image_models.start_job", return_value="job-2") as start_job,
            patch("api.main._await_image_job", AsyncMock(return_value=b"\x89PNG-fake")),
            patch("api.main.chat_store.set_visual_reference", AsyncMock(return_value=True)) as set_reference,
            patch("api.main.visual_reference.resolve_reference") as resolve,
        ):
            response, attachment = await main._render_chat_image(
                "local-user",
                "a mountain at dawn",
                "juggernaut",
                "session-1",
                operation="chat_direct_generate",
                character_id="character-1",
            )

        resolve.assert_not_called()  # direct generation never resolves/consumes a reference
        start_job.assert_called_once()
        set_reference.assert_awaited_once()
        reference = set_reference.await_args.args[2]
        self.assertEqual(reference["generation_id"], response.generation_id)
        self.assertEqual(reference["character_id"], "character-1")
        self.assertEqual(reference["method"], "chat_direct_generate")
        self.assertIsNone(attachment.reference_status)  # no reference was consulted for this render

    async def test_direct_edit_replaces_a_previous_reference_on_success(self):
        with (
            patch("api.main.image_models.start_edit_job", return_value="job-3") as start_edit,
            patch("api.main._await_image_job", AsyncMock(return_value=b"\x89PNG-fake")),
            patch("api.main.chat_store.set_visual_reference", AsyncMock(return_value=True)) as set_reference,
        ):
            response, _attachment = await main._render_chat_image(
                "local-user",
                "make it sunset",
                "juggernaut",
                "session-1",
                mode="image-to-image",
                source_bytes=b"uploaded-bytes",
                operation="chat_direct_edit",
            )

        start_edit.assert_called_once()
        set_reference.assert_awaited_once()
        reference = set_reference.await_args.args[2]
        self.assertEqual(reference["generation_id"], response.generation_id)
        self.assertEqual(reference["method"], "chat_direct_edit")

    async def test_failed_generation_leaves_the_reference_untouched(self):
        with (
            patch("api.main.image_models.start_job", return_value="job-4"),
            patch("api.main._await_image_job", AsyncMock(side_effect=RuntimeError("comfyui exploded"))),
            patch("api.main.chat_store.set_visual_reference", AsyncMock()) as set_reference,
        ):
            with self.assertRaises(RuntimeError):
                await main._render_chat_image(
                    "local-user", "a cat", "juggernaut", "session-1", operation="chat_direct_generate",
                )

        set_reference.assert_not_awaited()

    async def test_roleplay_visual_replaces_the_previous_reference_on_success(self):
        stored = {"type": "generated_image", "generation_id": "old-gen"}
        resolved = main.visual_reference.ResolvedReference(
            image_bytes=b"old-scene-bytes", status="continuing_from_latest_image", message="Continuing from the latest generated image."
        )
        with (
            patch("api.main.chat_store.get_visual_reference", AsyncMock(return_value=stored)),
            patch("api.main.visual_reference.resolve_reference", return_value=resolved),
            patch("api.main.image_models.start_scene_job", return_value="job-5"),
            patch("api.main._await_image_job", AsyncMock(return_value=b"\x89PNG-fake")),
            patch("api.main.chat_store.set_visual_reference", AsyncMock(return_value=True)) as set_reference,
        ):
            response, _attachment = await main._render_chat_image(
                "local-user",
                "they step into the garden",
                "juggernaut",
                "session-1",
                prompt_kind="image_scene",
                operation="chat_visual",
                use_visual_reference=True,
            )

        new_reference = set_reference.await_args.args[2]
        self.assertNotEqual(new_reference["generation_id"], "old-gen")
        self.assertEqual(new_reference["generation_id"], response.generation_id)

    async def test_no_session_id_skips_reference_bookkeeping(self):
        with (
            patch("api.main.image_models.start_job", return_value="job-6"),
            patch("api.main._await_image_job", AsyncMock(return_value=b"\x89PNG-fake")),
            patch("api.main.chat_store.set_visual_reference", AsyncMock()) as set_reference,
        ):
            await main._render_chat_image("local-user", "a cat", "juggernaut", None, operation="chat_direct_generate")

        set_reference.assert_not_awaited()


class NonVisualChatUnaffectedTests(_IsolatedDatabaseMixin, unittest.IsolatedAsyncioTestCase):
    async def test_no_image_directive_never_renders_or_touches_the_reference(self):
        request = main.ChatRequest(
            user_id="local-user", session_id="session-1", message="just talking, no visuals",
        )
        self.assertFalse(request.allow_image_generation)
        with (
            patch("api.main._render_chat_image", AsyncMock()) as render,
            patch("api.main.chat_store.append_turn", AsyncMock()),
        ):
            persisted = await main._persist_character_reply(
                req=request,
                character={"id": "character-1", "user_id": "local-user"},
                history=[],
                message=request.message,
                raw_reply="Just a plain reply, no directive.",
                input_attachment=None,
                chat_model="local-model",
            )

        render.assert_not_called()
        self.assertIsNone(persisted["image"])
        self.assertIsNone(persisted["image_error"])


if __name__ == "__main__":
    unittest.main()
