import os
import unittest
from unittest.mock import patch

from api import main, workflows


class WorkflowRuntimeTests(unittest.IsolatedAsyncioTestCase):
    async def test_disabled_engine_uses_plain_system_prompt_and_pinned_model(self):
        session = {"model": "local-heretic", "workflow": "roleplay"}
        settings = {
            "name": "Jinx",
            "system_prompt": "Answer directly and do not invent scenes.",
            "chat_model": "local-default",
        }

        with patch.object(main.workflows, "enabled", return_value=False), patch.object(
            main.workflows, "prepare"
        ) as prepare:
            system_prompt, model = await main._prepare_workflow_prompt(
                session,
                settings,
                "hi",
                history=[],
                context="Persona\nYou are a roleplay character.",
            )

        self.assertEqual(system_prompt, settings["system_prompt"])
        self.assertEqual(model, session["model"])
        prepare.assert_not_called()

    async def test_disabled_engine_does_not_discover_workflow_models(self):
        with patch.object(main.workflows, "enabled", return_value=False), patch.object(
            main.models_download, "list_chat_models"
        ) as list_models:
            selected = await main._route_workflow_model("roleplay", "local-default")

        self.assertIsNone(selected)
        list_models.assert_not_called()

    def test_disabled_engine_never_calls_configured_langflow(self):
        with patch.object(workflows, "CHAT_WORKFLOWS_ENABLED", False), patch.dict(
            os.environ,
            {
                "LANGFLOW_BASE_URL": "http://127.0.0.1:7860",
                "LANGFLOW_FLOW_IDS": '{"roleplay":"flow-id"}',
            },
        ), patch("api.workflows.urllib.request.urlopen") as urlopen:
            result = workflows._langflow_instruction("roleplay", "hello")

        self.assertIsNone(result)
        urlopen.assert_not_called()


if __name__ == "__main__":
    unittest.main()
