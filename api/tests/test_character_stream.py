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


if __name__ == "__main__":
    unittest.main()
