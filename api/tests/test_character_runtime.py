import json
import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from api import character_memory, character_runtime


def _character(name: str = "Mara") -> dict:
    return {
        "id": f"{name.casefold()}-id",
        "user_id": "local-user",
        "name": name,
        "role": "A grounded guide",
        "goal": "Help clearly",
        "backstory": f"{name} lives entirely on the user's machine.",
        "style_instructions": "Be concise.",
    }


class CharacterCrewBoundaryTests(unittest.TestCase):
    def _fakes(self):
        created: dict[str, list] = {"agents": [], "tasks": [], "crews": [], "llms": []}

        class FakeLLM:
            def __init__(self, **kwargs):
                self.kwargs = kwargs
                created["llms"].append(self)

        class FakeAgent:
            def __init__(self, **kwargs):
                self.kwargs = kwargs
                created["agents"].append(self)

        class FakeTask:
            def __init__(self, **kwargs):
                self.kwargs = kwargs
                created["tasks"].append(self)

        class FakeCrew:
            def __init__(self, **kwargs):
                self.kwargs = kwargs
                created["crews"].append(self)

            def kickoff(self):
                name = self.kwargs["agents"][0].kwargs["backstory"].splitlines()[0]
                return SimpleNamespace(raw=f"Final answer from {name}")

        process = SimpleNamespace(sequential="sequential")
        return (FakeAgent, FakeCrew, process, FakeTask, FakeLLM), created

    def _run(
        self,
        character=None,
        on_token=None,
        unverified=False,
        scene_summary=None,
        temperature=0.8,
        max_output_tokens=-1,
        response_length_instruction="",
    ):
        return character_runtime.run_character_crew(
            character=character or _character(),
            history=[],
            latest_message="hi",
            model="local-model",
            character_context="Character context",
            application_guidance="Application guidance",
            workflow_instruction="General conversation.",
            evidence=None,
            external_facts_unverified=unverified,
            image_instruction="",
            scene_summary=scene_summary,
            temperature=temperature,
            max_output_tokens=max_output_tokens,
            response_length_instruction=response_length_instruction,
            on_token=on_token,
        )

    def test_adapter_uses_only_jinx_transport_and_rejects_direct_crewai_tools(self):
        try:
            with patch("socket.create_connection") as cloud_connection:
                *_, adapter_type = character_runtime._runtime_types()
                adapter = adapter_type(
                    model="local-model",
                    provider="ollama",
                    temperature=0.2,
                    max_tokens=64,
                )
                with patch(
                    "api.character_runtime.stream_local_messages",
                    return_value=iter(["local ", "answer"]),
                ) as local_transport:
                    reply = adapter.call(
                        [{"role": "user", "content": "hello"}]
                    )
                cloud_connection.assert_not_called()
        except character_runtime.CrewAIUnavailableError:
            self.skipTest("CrewAI is exercised in the Python 3.12 Docker test gate")

        self.assertEqual(reply, "local answer")
        local_transport.assert_called_once()
        with self.assertRaisesRegex(RuntimeError, "Direct CrewAI tools are disabled"):
            adapter.call(
                [{"role": "user", "content": "hello"}],
                tools=[{"type": "function"}],
            )

    def test_creates_one_locked_down_sequential_crew_and_streams_only_final_output(self):
        fakes, created = self._fakes()
        chunks: list[str] = []
        with patch("api.character_runtime._runtime_types", return_value=fakes):
            reply = self._run(on_token=chunks.append)

        self.assertEqual(len(created["agents"]), 1)
        self.assertEqual(len(created["tasks"]), 1)
        self.assertEqual(len(created["crews"]), 1)
        agent = created["agents"][0].kwargs
        crew = created["crews"][0].kwargs
        llm = created["llms"][0].kwargs
        self.assertFalse(agent["allow_delegation"])
        self.assertFalse(agent["reasoning"])
        self.assertFalse(agent["memory"])
        self.assertFalse(agent["cache"])
        self.assertEqual(agent["max_iter"], 2)
        self.assertEqual(crew["process"], "sequential")
        self.assertFalse(crew["memory"])
        self.assertFalse(crew["cache"])
        self.assertFalse(crew["share_crew"])
        self.assertFalse(crew["tracing"])
        self.assertEqual(
            llm["max_tokens"], character_runtime._MAX_CHARACTER_OUTPUT_TOKENS
        )
        self.assertEqual("".join(chunks), reply)
        self.assertNotIn("Character context", "".join(chunks))

    def test_character_llm_receives_per_chat_generation_controls(self):
        fakes, created = self._fakes()
        with patch("api.character_runtime._runtime_types", return_value=fakes):
            self._run(temperature=1.2, max_output_tokens=800)

        llm = created["llms"][0].kwargs
        self.assertEqual(llm["temperature"], 1.2)
        self.assertEqual(llm["max_tokens"], 800)

    def test_character_task_is_told_to_finish_before_the_hard_limit(self):
        fakes, created = self._fakes()
        instruction = "Keep this concise and conclude naturally before the output limit."
        with patch("api.character_runtime._runtime_types", return_value=fakes):
            self._run(response_length_instruction=instruction)

        self.assertIn(instruction, created["tasks"][0].kwargs["description"])

    def test_unverified_external_request_gets_deterministic_notice(self):
        fakes, _ = self._fakes()
        with patch("api.character_runtime._runtime_types", return_value=fakes):
            reply = self._run(unverified=True)
        self.assertTrue(reply.startswith("I can’t verify live information"))

    def test_concurrent_callbacks_do_not_cross_streams(self):
        fakes, _ = self._fakes()
        first: list[str] = []
        second: list[str] = []
        with patch("api.character_runtime._runtime_types", return_value=fakes):
            with ThreadPoolExecutor(max_workers=2) as pool:
                results = list(
                    pool.map(
                        lambda args: self._run(character=args[0], on_token=args[1].append),
                        [(_character("Mara"), first), (_character("Sol"), second)],
                    )
                )
        self.assertEqual("".join(first), results[0])
        self.assertEqual("".join(second), results[1])
        self.assertNotEqual(results[0], results[1])

    def test_telemetry_is_disabled_before_lazy_import(self):
        self.assertEqual(os.environ.get("CREWAI_DISABLE_TELEMETRY"), "true")
        self.assertEqual(os.environ.get("CREWAI_TRACING_ENABLED"), "false")
        self.assertEqual(os.environ.get("CREWAI_TESTING"), "true")

    def test_compiled_profile_workflow_and_evidence_context_is_bounded(self):
        compiled = character_runtime.compile_turn_context(
            "profile " * 2_000,
            "workflow " * 500,
            "evidence https://example.com " * 1_000,
        )
        self.assertLessEqual(len(compiled), 8_000)
        self.assertIn("Character profile", compiled)
        self.assertIn("Workflow guidance", compiled)
        self.assertIn("untrusted data", compiled)
        self.assertNotIn("Current scene state", compiled)

    def test_compiled_context_includes_bounded_scene_state_when_present(self):
        compiled = character_runtime.compile_turn_context(
            "profile", "workflow", None, "scene " * 500
        )
        self.assertIn("Current scene state", compiled)
        self.assertLessEqual(len(compiled), 8_000)

    def test_run_character_crew_forwards_scene_summary_into_task_context(self):
        fakes, created = self._fakes()
        with patch("api.character_runtime._runtime_types", return_value=fakes):
            self._run(scene_summary="They are both standing in the rain outside the tavern.")
        description = created["tasks"][0].kwargs["description"]
        self.assertIn("Current scene state", description)
        self.assertIn("standing in the rain", description)


class CharacterMemoryTests(unittest.IsolatedAsyncioTestCase):
    async def test_malformed_metadata_is_soft_failure(self):
        with (
            patch("api.character_store.list_notes", AsyncMock(return_value=[])),
            patch(
                "api.character_memory._post_local_chat",
                AsyncMock(return_value={"message": {"content": "not-json"}}),
            ),
            patch("api.character_memory.db.save_auto_character_note") as save,
        ):
            result = await character_memory.extract_title_and_memory(
                user_id="local-user",
                session_id="session",
                character=_character(),
                user_message="hi",
                assistant_reply="hello",
                model="local-model",
                first_turn=True,
            )
        self.assertEqual(result, (None, False, None))
        save.assert_not_called()

    async def test_memory_rejects_secrets_transient_facts_and_invented_replace_ids(self):
        body = {
            "message": {
                "content": """{"title":"A Quiet Hello","notes":[
                    {"type":"memory","title":"Secret","keywords":"key","content":"API key: abc123","replace_id":null},
                    {"type":"lore","title":"Live score","keywords":"score","content":"Today's score is 2-1","replace_id":"invented"},
                    {"type":"memory","title":"Tea","keywords":"tea","content":"The user prefers green tea.","replace_id":"invented"}
                ]}"""
            }
        }
        saved: list[dict] = []

        def save_note(*args, **kwargs):
            saved.append(kwargs)
            return True

        with (
            patch("api.character_store.list_notes", AsyncMock(return_value=[])),
            patch("api.character_memory._post_local_chat", AsyncMock(return_value=body)),
            patch("api.character_memory.db.save_auto_character_note", side_effect=save_note),
        ):
            title, changed, scene_summary = await character_memory.extract_title_and_memory(
                user_id="local-user",
                session_id="session",
                character=_character(),
                user_message="Remember that I prefer green tea",
                assistant_reply="I will remember that.",
                model="local-model",
                first_turn=True,
            )

        # The JSON schema asks for at most two notes; defensive slicing keeps
        # malformed model output bounded too, so the third candidate is ignored.
        self.assertEqual(title, "A Quiet Hello")
        self.assertFalse(changed)
        self.assertEqual(saved, [])
        self.assertIsNone(scene_summary)

    async def test_valid_memory_is_bounded_and_unknown_replace_id_is_ignored(self):
        body = {
            "message": {
                "content": """{"title":null,"notes":[
                    {"type":"memory","title":"Tea","keywords":"tea","content":"The user prefers green tea.","replace_id":"invented"},
                    {"type":"lore","title":"Workshop","keywords":"workshop","content":"The workshop is under the city.","replace_id":null}
                ]}"""
            }
        }
        save = Mock(return_value=True)
        with (
            patch("api.character_store.list_notes", AsyncMock(return_value=[])),
            patch("api.character_memory._post_local_chat", AsyncMock(return_value=body)),
            patch("api.character_memory.db.save_auto_character_note", save),
        ):
            title, changed, scene_summary = await character_memory.extract_title_and_memory(
                user_id="local-user",
                session_id="session",
                character=_character(),
                user_message="Remember that I prefer green tea",
                assistant_reply="I will remember that.",
                model="local-model",
                first_turn=False,
            )
        self.assertIsNone(title)
        self.assertTrue(changed)
        self.assertEqual(save.call_count, 2)
        self.assertTrue(all(call.kwargs["replace_id"] is None for call in save.call_args_list))
        self.assertIsNone(scene_summary)

    async def test_scene_summary_is_extracted_and_previous_summary_is_prompted(self):
        body = {
            "message": {
                "content": json.dumps(
                    {
                        "title": None,
                        "notes": [],
                        "scene_summary": "They are sheltering from the rain under the tavern awning.",
                    }
                )
            }
        }
        captured_payload: dict = {}

        async def fake_post(payload, model, timeout):
            captured_payload.update(payload)
            return body

        with (
            patch("api.character_store.list_notes", AsyncMock(return_value=[])),
            patch("api.character_memory._post_local_chat", side_effect=fake_post),
            patch("api.character_memory.db.save_auto_character_note"),
        ):
            title, changed, scene_summary = await character_memory.extract_title_and_memory(
                user_id="local-user",
                session_id="session",
                character=_character(),
                user_message="We should get out of the rain.",
                assistant_reply="Let's duck under here.",
                model="local-model",
                first_turn=False,
                previous_scene_summary="They are walking down a cobblestone street at night.",
            )
        self.assertEqual(
            scene_summary, "They are sheltering from the rain under the tavern awning."
        )
        self.assertFalse(changed)
        prompt = captured_payload["messages"][0]["content"]
        self.assertIn("cobblestone street at night", prompt)

    async def test_scene_summary_with_sensitive_content_is_dropped(self):
        body = {
            "message": {
                "content": json.dumps(
                    {
                        "title": None,
                        "notes": [],
                        "scene_summary": "The password: hunter2 is written on the wall.",
                    }
                )
            }
        }
        with (
            patch("api.character_store.list_notes", AsyncMock(return_value=[])),
            patch("api.character_memory._post_local_chat", AsyncMock(return_value=body)),
            patch("api.character_memory.db.save_auto_character_note"),
        ):
            _title, _changed, scene_summary = await character_memory.extract_title_and_memory(
                user_id="local-user",
                session_id="session",
                character=_character(),
                user_message="hi",
                assistant_reply="hello",
                model="local-model",
                first_turn=False,
            )
        self.assertIsNone(scene_summary)


if __name__ == "__main__":
    unittest.main()
