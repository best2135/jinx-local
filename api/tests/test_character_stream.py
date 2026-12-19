import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from api import main


def _event(chunk: str | bytes) -> dict:
    text = chunk.decode() if isinstance(chunk, bytes) else chunk
    return json.loads(text.removeprefix("data: ").strip())


class CharacterStreamTests(unittest.IsolatedAsyncioTestCase):
    async def _response_events(self, *, metadata_result=("First meeting", True)) -> list[dict]:
        req = main.ChatRequest(
            user_id="local-user",
            session_id="session",
            message="hi",
            image_mode="chat",
        )
        character = {
            "id": "character",
            "name": "Mara",
            "role": "Guide",
            "goal": "Help",
            "backstory": "Local guide",
            "style_instructions": "",
        }
        turn = {
            "character": character,
            "model": "local-model",
            "model_warning": None,
            "character_context": "Character context",
            "application_guidance": "Application guidance",
            "workflow_instruction": "General conversation",
            "evidence": None,
            "evidence_used": False,
            "external_facts_unverified": False,
            "tool_warnings": [],
            "scene_summary": None,
        }

        def crew(**kwargs):
            kwargs["on_token"]("Hello ")
            kwargs["on_token"]("there.")
            return "Hello there."

        with (
            patch("api.main._require_internal_secret"),
            patch(
                "api.main.chat_store.get_session",
                AsyncMock(return_value={"id": "session", "character_id": "character"}),
            ),
            patch("api.main.chat_store.recent_turns", AsyncMock(return_value=[])),
            patch(
                "api.main.settings_store.get_assistant_settings",
                AsyncMock(
                    return_value={
                        "name": "Jinx",
                        "system_prompt": "Be helpful",
                        "chat_model": "local-model",
                        "internet_enabled": False,
                        "mcp_servers": [],
                    }
                ),
            ),
            patch("api.main._prepare_chat_attachments", AsyncMock(return_value=([], None))),
            patch("api.main.route_image_intent", return_value=SimpleNamespace(route="chat")),
            patch("api.main._character_turn_inputs", AsyncMock(return_value=turn)),
            patch("api.main.character_runtime.run_character_crew", side_effect=crew),
            patch(
                "api.main._persist_character_reply",
                AsyncMock(
                    return_value={
                        "reply": "Hello there.",
                        "image": None,
                        "image_error": None,
                        "is_first_turn": True,
                        "model": "local-model",
                    }
                ),
            ),
            patch("api.main._extract_character_metadata", AsyncMock(return_value=metadata_result)),
        ):
            response = await main.chat_stream(req, None)
            return [_event(chunk) async for chunk in response.body_iterator]

    async def test_final_tokens_precede_response_done_then_memory_and_done(self):
        events = await self._response_events()
        token_indexes = [index for index, event in enumerate(events) if "token" in event]
        response_done_index = next(
            index
            for index, event in enumerate(events)
            if event.get("response_done") and not event.get("done")
        )
        memory_index = next(
            index for index, event in enumerate(events) if event.get("status") == "Saving character memory…"
        )
        done_index = next(index for index, event in enumerate(events) if event.get("done"))

        self.assertEqual("".join(events[index]["token"] for index in token_indexes), "Hello there.")
        self.assertLess(max(token_indexes), response_done_index)
        self.assertLess(response_done_index, memory_index)
        self.assertLess(memory_index, done_index)
        self.assertEqual(events[done_index]["character_id"], "character")
        self.assertTrue(events[done_index]["memory_changed"])
        self.assertFalse(any("error" in event for event in events))

    async def test_metadata_failure_is_soft_after_response_is_saved(self):
        req = main.ChatRequest(user_id="local-user", session_id="session", message="hi")
        with patch(
            "api.main.character_memory.extract_title_and_memory",
            AsyncMock(side_effect=TimeoutError("metadata timed out")),
        ):
            title, changed = await main._extract_character_metadata(
                req=req,
                character={"id": "character"},
                message="hi",
                reply="hello",
                chat_model="local-model",
                is_first_turn=True,
            )
        self.assertIsNone(title)
        self.assertFalse(changed)

    async def test_internet_disabled_skips_evidence_network_and_marks_live_facts_unverified(self):
        character = {
            "id": "character",
            "user_id": "local-user",
            "name": "Mara",
            "role": "Guide",
            "goal": "Help",
            "backstory": "Local guide",
            "style_instructions": "",
            "model_override": None,
            "allow_web_search": True,
            "allow_web_fetch": True,
            "allowed_mcp_urls": ["http://127.0.0.1:8001/mcp"],
            "archived_at": None,
        }
        settings = {
            "name": "Jinx",
            "system_prompt": "Be helpful",
            "chat_model": "global-model",
            "internet_enabled": True,
            "mcp_servers": [],
            "tool_router_model": "router",
        }
        with (
            patch("api.main.character_store.get_character", AsyncMock(return_value=character)),
            patch(
                "api.main.character_store.compile_character_context",
                AsyncMock(return_value="Character context"),
            ),
            patch("api.main.collect_internet_evidence", AsyncMock()) as collect,
        ):
            turn = await main._character_turn_inputs(
                session={
                    "character_id": "character",
                    "model": "session-model",
                    "workflow": "general",
                    "internet_enabled": False,
                },
                user_id="local-user",
                settings=settings,
                history=[],
                message="What is the latest score?",
            )

        collect.assert_not_awaited()
        self.assertTrue(turn["external_facts_unverified"])
        self.assertFalse(turn["evidence_used"])

    async def test_archived_character_continues_with_missing_model_fallback_warning(self):
        character = {
            "id": "character",
            "user_id": "local-user",
            "name": "Mara",
            "role": "Guide",
            "goal": "Help",
            "backstory": "Local guide",
            "style_instructions": "",
            "model_override": "missing-model:latest",
            "allow_web_search": False,
            "allow_web_fetch": False,
            "allowed_mcp_urls": [],
            "archived_at": "2026-08-23T00:00:00Z",
        }
        settings = {
            "name": "Jinx",
            "system_prompt": "Be helpful",
            "chat_model": "global-model",
            "internet_enabled": False,
            "mcp_servers": [],
            "tool_router_model": "router",
        }
        with (
            patch("api.main.character_store.get_character", AsyncMock(return_value=character)),
            patch(
                "api.main.character_store.compile_character_context",
                AsyncMock(return_value="Character context"),
            ),
            patch("api.main.models_download.resolve_installed_chat_model", return_value=None),
        ):
            turn = await main._character_turn_inputs(
                session={
                    "character_id": "character",
                    "model": "session-model",
                    "workflow": "general",
                    "internet_enabled": False,
                },
                user_id="local-user",
                settings=settings,
                history=[],
                message="hi",
            )

        self.assertEqual(turn["model"], "session-model")
        self.assertIn("missing-model:latest", turn["model_warning"])

    async def test_locked_character_update_returns_409(self):
        request = main.SessionUpdateRequest(
            user_id="local-user",
            character_id="other-character",
            update_character=True,
        )
        with (
            patch("api.main._require_internal_secret"),
            patch("api.main.settings_store.get_chat_model", AsyncMock(return_value="model")),
            patch(
                "api.main.chat_store.get_session",
                AsyncMock(return_value={"id": "session"}),
            ),
            patch(
                "api.main.chat_store.update_session_character",
                AsyncMock(return_value="locked"),
            ),
        ):
            with self.assertRaises(main.HTTPException) as raised:
                await main.update_chat_session("session", request, None)
        self.assertEqual(raised.exception.status_code, 409)

    async def test_direct_image_request_bypasses_character_crew(self):
        request = main.ChatRequest(
            user_id="local-user",
            session_id="session",
            message="draw a moonlit city",
            image_mode="image_generate",
        )
        direct_result = main.ChatResponse(
            reply="",
            backend="local:image:base",
            model="base",
            mode="image_generate",
        )
        with (
            patch("api.main._require_internal_secret"),
            patch(
                "api.main.chat_store.get_session",
                AsyncMock(return_value={"id": "session", "character_id": "character"}),
            ),
            patch("api.main.chat_store.recent_turns", AsyncMock(return_value=[])),
            patch(
                "api.main.settings_store.get_assistant_settings",
                AsyncMock(return_value={}),
            ),
            patch("api.main._prepare_chat_attachments", AsyncMock(return_value=([], None))),
            patch(
                "api.main.route_image_intent",
                return_value=SimpleNamespace(route="image_generate"),
            ),
            patch(
                "api.main._handle_direct_image_chat",
                AsyncMock(return_value=direct_result),
            ) as direct,
            patch("api.main._character_turn_inputs", AsyncMock()) as character_inputs,
            patch("api.main.character_runtime.run_character_crew") as crew,
        ):
            response = await main.chat_stream(request, None)
            events = [_event(chunk) async for chunk in response.body_iterator]

        direct.assert_awaited_once()
        character_inputs.assert_not_awaited()
        crew.assert_not_called()
        self.assertEqual(events[0]["status"], "Generating image…")
        self.assertTrue(events[1]["done"])
        self.assertEqual(events[1]["mode"], "image_generate")

    async def test_direct_video_request_has_generation_status_and_bypasses_character_crew(self):
        request = main.ChatRequest(
            user_id="local-user",
            session_id="session",
            message="create a moonlit video",
            image_mode="video_generate",
        )
        direct_result = main.ChatResponse(
            reply="I created that video.",
            backend="local:video:wan22",
            model="local-model",
            mode="video_generate",
        )
        with (
            patch("api.main._require_internal_secret"),
            patch("api.main.chat_store.get_session", AsyncMock(return_value={"id": "session", "character_id": "character"})),
            patch("api.main.chat_store.recent_turns", AsyncMock(return_value=[])),
            patch("api.main.settings_store.get_assistant_settings", AsyncMock(return_value={})),
            patch("api.main._prepare_chat_attachments", AsyncMock(return_value=([], None))),
            patch("api.main.route_video_intent", return_value=SimpleNamespace(generate=True)),
            patch("api.main._handle_direct_video_chat", AsyncMock(return_value=direct_result)) as direct,
            patch("api.main._character_turn_inputs", AsyncMock()) as character_inputs,
        ):
            response = await main.chat_stream(request, None)
            events = [_event(chunk) async for chunk in response.body_iterator]

        direct.assert_awaited_once()
        character_inputs.assert_not_awaited()
        self.assertEqual(events[0]["status"], "Generating video…")
        self.assertTrue(events[1]["done"])
        self.assertEqual(events[1]["mode"], "video_generate")

    async def test_visual_directive_is_stripped_before_memory_extraction(self):
        request = main.ChatRequest(
            user_id="local-user",
            session_id="session",
            message="Show me the room",
            allow_image_generation=True,
        )
        raw_reply = (
            "The lanterns glow softly.\n"
            "<image_prompt>a secret cinematic render prompt</image_prompt>"
        )
        with (
            patch("api.main._select_installed_image_model", AsyncMock(return_value=None)),
            patch("api.main.chat_store.append_turn", AsyncMock()) as append_turn,
        ):
            persisted = await main._persist_character_reply(
                req=request,
                character={"id": "character", "user_id": "local-user"},
                history=[],
                message=request.message,
                raw_reply=raw_reply,
                input_attachment=None,
                chat_model="local-model",
            )

        self.assertEqual(persisted["reply"], "The lanterns glow softly.")
        self.assertNotIn("image_prompt", append_turn.await_args_list[-1].args[2])

        with patch(
            "api.main.character_memory.extract_title_and_memory",
            AsyncMock(return_value=(None, False, None)),
        ) as extract:
            await main._extract_character_metadata(
                req=request,
                character={"id": "character"},
                message=request.message,
                reply=persisted["reply"],
                chat_model="local-model",
                is_first_turn=True,
            )
        self.assertEqual(
            extract.await_args.kwargs["assistant_reply"],
            "The lanterns glow softly.",
        )

    async def test_visual_directive_render_uses_the_image_scene_enhancer_kind(self):
        # The <image_prompt> directive is already a complete, context-accurate
        # scene description authored by the chat model itself — it must not
        # be run through the enhancer's generic "elaborate a short idea" path
        # (prompt_enhancer.py's "image" kind), which invents unrelated detail.
        request = main.ChatRequest(
            user_id="local-user",
            session_id="session",
            message="Show me the room",
            allow_image_generation=True,
        )
        raw_reply = "The lanterns glow softly.\n<image_prompt>a lantern-lit room</image_prompt>"
        with (
            patch("api.main._select_installed_image_model", AsyncMock(return_value="base")),
            patch("api.main.chat_store.append_turn", AsyncMock()),
            patch(
                "api.main._render_chat_image",
                AsyncMock(return_value=(None, None)),
            ) as render,
        ):
            await main._persist_character_reply(
                req=request,
                character={"id": "character", "user_id": "local-user"},
                history=[],
                message=request.message,
                raw_reply=raw_reply,
                input_attachment=None,
                chat_model="local-model",
            )

        render.assert_awaited_once_with(
            "local-user",
            "a lantern-lit room",
            "base",
            "session",
            prompt_kind="image_scene",
            operation="chat_visual",
            use_visual_reference=True,
            character={"id": "character", "user_id": "local-user"},
        )

    async def test_scene_generation_saves_only_an_image_assistant_turn(self):
        request = main.ChatSceneRequest(
            user_id="local-user",
            session_id="session",
            image_model="base",
        )
        image = main.ChatImageResponse(
            generation_id="generation",
            prompt="current scene",
            model="base",
            image_base64="aW1hZ2U=",
        )
        attachment = main.ChatAttachment(
            kind="image",
            generation_id="generation",
            prompt="current scene",
            model="base",
        )
        character = {
            "id": "character",
            "user_id": "local-user",
            "name": "Mara",
            "role": "Guide",
            "backstory": "A lantern keeper",
            "style_instructions": "Cinematic",
        }
        with (
            patch("api.main._require_internal_secret"),
            patch(
                "api.main.chat_store.get_session",
                AsyncMock(
                    return_value={
                        "id": "session",
                        "model": "local-model",
                        "character_id": "character",
                    }
                ),
            ),
            patch(
                "api.main.chat_store.recent_turns",
                AsyncMock(
                    return_value=[
                        {"role": "USER", "message": "We enter the lantern room."},
                        {"role": "CHATBOT", "message": "Warm light fills the room."},
                    ]
                ),
            ),
            patch("api.main.character_store.get_character", AsyncMock(return_value=character)),
            patch(
                "api.main.character_store.compile_character_context",
                AsyncMock(return_value="Character name: Mara\n\nDurable memory:\n- Mara fears deep water."),
            ) as compile_context,
            patch("api.main._select_installed_image_model", AsyncMock(return_value="base")),
            patch(
                "api.main._render_chat_image",
                AsyncMock(return_value=(image, attachment)),
            ) as render,
            patch("api.main.chat_store.append_turn", AsyncMock()) as append_turn,
        ):
            response = await main.generate_chat_scene(request, None)

        self.assertEqual(response.reply, "")
        self.assertEqual(response.image.generation_id, "generation")
        # Draws from character profile + durable memory (compile_character_context,
        # keyed off the latest real message) and recent conversation history.
        compile_context.assert_awaited_once_with(character, "Warm light fills the room.")
        self.assertIn("fears deep water", render.await_args.args[1])
        self.assertIn("Warm light", render.await_args.args[1])
        self.assertEqual(render.await_args.kwargs["operation"], "chat_scene")
        self.assertTrue(render.await_args.kwargs["use_visual_reference"])
        self.assertEqual(render.await_args.kwargs["character"], character)
        append_turn.assert_awaited_once_with(
            "session", "CHATBOT", "", attachment.model_dump()
        )

    async def test_scene_generation_requires_saved_conversation_context(self):
        request = main.ChatSceneRequest(
            user_id="local-user", session_id="session", image_model="base"
        )
        with (
            patch("api.main._require_internal_secret"),
            patch(
                "api.main.chat_store.get_session",
                AsyncMock(return_value={"id": "session", "model": "local-model"}),
            ),
            patch("api.main.chat_store.recent_turns", AsyncMock(return_value=[])),
            patch("api.main._render_chat_image", AsyncMock()) as render,
        ):
            with self.assertRaises(main.HTTPException) as raised:
                await main.generate_chat_scene(request, None)

        self.assertEqual(raised.exception.status_code, 409)
        render.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
