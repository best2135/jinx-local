import unittest
from unittest.mock import patch

from api import llm


class LocalGenerationControlTests(unittest.TestCase):
    @patch("api.llm._supports_think", return_value=False)
    @patch("api.llm._post_local")
    def test_non_streaming_request_forwards_temperature_and_output_limit(
        self, mock_post_local, _mock_supports_think
    ):
        mock_post_local.return_value = {"message": {"content": "done"}}

        reply = llm._call_local(
            [],
            "hello",
            "system",
            "test-model",
            temperature=1.2,
            max_output_tokens=800,
        )

        self.assertEqual(reply, "done")
        self.assertEqual(
            mock_post_local.call_args.args[0]["options"],
            {"temperature": 1.2, "num_predict": 800},
        )

    @patch("api.llm._supports_think", return_value=False)
    @patch("api.llm._post_local")
    def test_non_streaming_request_can_unload_model_after_reply(
        self, mock_post_local, _mock_supports_think
    ):
        mock_post_local.return_value = {"message": {"content": "done"}}

        llm._call_local([], "hello", "system", "test-model", keep_alive=0)

        self.assertEqual(mock_post_local.call_args.args[0]["keep_alive"], 0)

    @patch("api.llm.stream_local_messages", return_value=iter(["done"]))
    def test_streaming_request_forwards_temperature_and_output_limit(self, mock_stream):
        self.assertEqual(
            list(
                llm.stream_local(
                    [],
                    "hello",
                    "system",
                    "test-model",
                    temperature=0.2,
                    max_output_tokens=320,
                )
            ),
            ["done"],
        )
        self.assertEqual(mock_stream.call_args.kwargs["temperature"], 0.2)
        self.assertEqual(mock_stream.call_args.kwargs["max_output_tokens"], 320)


if __name__ == "__main__":
    unittest.main()
