import unittest
from unittest.mock import AsyncMock, patch

from api import internet_tools, llm, models_download, settings_store


class InternetSettingsTests(unittest.TestCase):
    def test_mcp_servers_are_bounded_and_require_http_urls(self):
        servers = settings_store.normalize_mcp_servers(
            [{"name": "Local tools", "url": "http://127.0.0.1:8010/mcp", "enabled": True}]
        )
        self.assertEqual(
            servers,
            [{"name": "Local tools", "url": "http://127.0.0.1:8010/mcp", "enabled": True}],
        )
        with self.assertRaises(ValueError):
            settings_store.normalize_mcp_servers(
                [{"name": "Unsafe", "url": "file:///tmp/server", "enabled": True}]
            )

    @patch("api.internet_tools.socket.getaddrinfo", return_value=[(None, None, None, None, ("127.0.0.1", 0))])
    def test_web_fetch_rejects_private_network_targets(self, _resolve):
        with self.assertRaises(internet_tools.InternetToolError):
            internet_tools._validate_public_web_url("http://example.test/private")

    @patch(
        "api.models_download._ollama_tag_entries",
        return_value=[
            {"model": "qwen3.5:9b", "capabilities": ["completion", "tools"]},
            {"model": "uncensored:latest", "capabilities": ["completion"]},
        ],
    )
    def test_tool_support_uses_ollamas_runtime_capabilities(self, _entries):
        self.assertTrue(models_download.chat_model_supports("qwen3.5:9b", "tools"))
        self.assertFalse(models_download.chat_model_supports("uncensored:latest", "tools"))


class LocalToolLoopTests(unittest.IsolatedAsyncioTestCase):
    async def test_changing_an_mcp_url_revokes_the_character_allowlist_entry(self):
        discover = AsyncMock(return_value=[])
        with patch("api.internet_tools._list_mcp_server_tools", discover):
            specs, registry, warnings = await internet_tools.available_tools(
                [
                    {
                        "name": "Local tools",
                        "url": "http://127.0.0.1:8010/new-mcp",
                        "enabled": True,
                    }
                ],
                allow_web_search=False,
                allow_web_fetch=False,
                allowed_mcp_urls={"http://127.0.0.1:8010/old-mcp"},
            )

        self.assertEqual((specs, registry, warnings), ([], {}, []))
        discover.assert_not_awaited()

    async def test_character_casual_message_collects_no_tools_or_router(self):
        with patch("api.internet_tools.available_tools", AsyncMock()) as available_tools:
            packet = await llm.collect_internet_evidence(
                [],
                "hi",
                "uncensored-local",
                [],
                "qwen3.8:27b",
                allow_web_search=True,
                allow_web_fetch=True,
                allowed_mcp_urls=set(),
            )
        self.assertFalse(packet.required)
        self.assertFalse(packet.tool_used)
        self.assertIsNone(packet.text)
        available_tools.assert_not_awaited()

    async def test_character_with_no_approved_tools_skips_router(self):
        with (
            patch("api.internet_tools.available_tools", AsyncMock(return_value=([], {}, []))),
            patch("api.models_download.resolve_installed_chat_model") as resolve,
            patch("api.llm._post_local_async", AsyncMock()) as post_local,
        ):
            packet = await llm.collect_internet_evidence(
                [],
                "What is the latest score?",
                "uncensored-local",
                [],
                "qwen3.8:27b",
                allow_web_search=False,
                allow_web_fetch=False,
                allowed_mcp_urls=set(),
            )
        self.assertTrue(packet.required)
        self.assertFalse(packet.tool_used)
        self.assertIn("unverified", packet.text)
        resolve.assert_not_called()
        post_local.assert_not_awaited()

    async def test_completion_only_character_with_approved_tool_needs_a_capable_router(self):
        tool = internet_tools.Tool(
            spec={
                "type": "function",
                "function": {
                    "name": "web_search",
                    "description": "search",
                    "parameters": {},
                },
            },
            call=AsyncMock(),
        )
        with (
            patch(
                "api.internet_tools.available_tools",
                AsyncMock(return_value=([tool.spec], {"web_search": tool}, [])),
            ),
            patch(
                "api.models_download.resolve_installed_chat_model",
                return_value=None,
            ),
            patch("api.models_download.chat_model_supports", return_value=False),
            patch("api.llm._post_local_async", AsyncMock()) as post_local,
        ):
            with self.assertRaises(llm.ToolRouterUnavailableError):
                await llm.collect_internet_evidence(
                    [],
                    "search for the latest result",
                    "completion-only",
                    [],
                    "missing-router",
                    allow_web_search=True,
                    allow_web_fetch=False,
                    allowed_mcp_urls=set(),
                )
        post_local.assert_not_awaited()

    async def test_tool_selection_and_final_answer_both_use_local_ollama(self):
        tool = internet_tools.Tool(
            spec={
                "type": "function",
                "function": {"name": "web_search", "description": "search", "parameters": {}},
            },
            call=AsyncMock(return_value='{"results":[]}'),
        )
        first = {
            "message": {
                "role": "assistant",
                "content": "",
                "tool_calls": [{"function": {"name": "web_search", "arguments": {"query": "Jinx"}}}],
            }
        }
        second = {"message": {"role": "assistant", "content": "Local final answer"}}

        with (
            patch("api.internet_tools.available_tools", AsyncMock(return_value=([tool.spec], {"web_search": tool}, []))),
            patch("api.models_download.chat_model_supports", return_value=True),
            patch("api.llm.asyncio.to_thread", AsyncMock(side_effect=lambda fn, *args: fn(*args))),
            patch("api.llm._post_local_async", AsyncMock(side_effect=[first, second])) as post_local,
        ):
            reply, warnings = await llm.call_local_with_internet_tools(
                [], "search for Jinx", "system", "qwen-local", [], "qwen3.5:9b"
            )

        self.assertEqual(reply, "Local final answer")
        self.assertEqual(warnings, [])
        self.assertEqual(post_local.call_count, 2)
        self.assertTrue(all(call.args[0]["model"] == "qwen-local" for call in post_local.call_args_list))
        tool.call.assert_awaited_once_with({"query": "Jinx"})

    async def test_completion_only_model_uses_hidden_router_then_writes_final_answer(self):
        tool = internet_tools.Tool(
            spec={
                "type": "function",
                "function": {"name": "web_search", "description": "search", "parameters": {}},
            },
            call=AsyncMock(return_value='{"results":[{"url":"https://example.com","title":"Result"}]}'),
        )
        router_call = {
            "message": {
                "role": "assistant",
                "content": "",
                "tool_calls": [{"function": {"name": "web_search", "arguments": {"query": "winner"}}}],
            }
        }
        router_evidence = {
            "message": {"role": "assistant", "content": "Winner: Example FC. Source: https://example.com"}
        }
        selected_answer = {
            "message": {"role": "assistant", "content": "Example FC won ([source](https://example.com))."}
        }

        def supports(model, capability):
            self.assertEqual(capability, "tools")
            return model == "qwen3.5:9b"

        status = AsyncMock()

        with (
            patch("api.internet_tools.available_tools", AsyncMock(return_value=([tool.spec], {"web_search": tool}, []))),
            patch("api.models_download.chat_model_supports", side_effect=supports),
            patch("api.models_download.resolve_installed_chat_model", return_value="qwen3.5:9b"),
            patch("api.llm.asyncio.to_thread", AsyncMock(side_effect=lambda fn, *args: fn(*args))),
            patch(
                "api.llm._post_local_async",
                AsyncMock(side_effect=[router_call, router_evidence, selected_answer]),
            ) as post_local,
        ):
            reply, warnings = await llm.call_local_with_internet_tools(
                [], "search who won?", "selected persona", "uncensored-local", [], "qwen3.5:9b", status
            )

        self.assertEqual(reply, "Example FC won ([source](https://example.com)).")
        self.assertEqual(warnings, [])
        self.assertEqual([call.args[0]["model"] for call in post_local.call_args_list], [
            "qwen3.5:9b",
            "qwen3.5:9b",
            "uncensored-local",
        ])
        self.assertNotIn("tools", post_local.call_args_list[-1].args[0])
        self.assertIn("Winner: Example FC", post_local.call_args_list[-1].args[0]["messages"][0]["content"])
        self.assertEqual(
            [call.args[0] for call in status.await_args_list],
            [
                "Asking qwen3.5:9b which tools to use…",
                "Searching the web for “winner”…",
                "Reviewing tool results…",
                "Writing the answer with the selected model…",
            ],
        )

    async def test_missing_hidden_router_fails_instead_of_guessing(self):
        with (
            patch("api.internet_tools.available_tools", AsyncMock(return_value=([], {}, []))),
            patch("api.models_download.chat_model_supports", return_value=False),
            patch("api.models_download.resolve_installed_chat_model", return_value=None),
            patch("api.llm.asyncio.to_thread", AsyncMock(side_effect=lambda fn, *args: fn(*args))),
        ):
            with self.assertRaises(llm.ToolRouterUnavailableError):
                await llm.call_local_with_internet_tools(
                    [], "search this", "system", "completion-only", [], "qwen3.5:9b"
                )

    async def test_casual_message_skips_hidden_router(self):
        status = AsyncMock()
        with (
            patch("api.models_download.chat_model_supports", return_value=False),
            patch("api.internet_tools.available_tools", AsyncMock()) as available_tools,
            patch("api.llm._call_local", return_value="hey there") as selected_model,
            patch("api.llm.asyncio.to_thread", AsyncMock(side_effect=lambda fn, *args, **kwargs: fn(*args, **kwargs))),
        ):
            reply, warnings = await llm.call_local_with_internet_tools(
                [], "hi", "persona", "uncensored-local", [], "qwen3.8:27b", status
            )

        self.assertEqual(reply, "hey there")
        self.assertEqual(warnings, [])
        available_tools.assert_not_awaited()
        selected_model.assert_called_once_with(
            [], "hi", "persona", "uncensored-local", temperature=0.9, max_output_tokens=-1
        )
        status.assert_awaited_once_with("Thinking with the selected model…")

