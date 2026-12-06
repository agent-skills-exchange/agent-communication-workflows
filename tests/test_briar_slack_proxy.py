"""Synthetic conversation wire-boundary tests; no model/provider calls."""
import importlib.util
import io
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent / "fixtures"))

SCRIPTS = Path(__file__).parents[1] / "skills" / "briar" / "scripts"
sys.path.insert(0, str(SCRIPTS))
SPEC = importlib.util.spec_from_file_location("slack_proxy_test", SCRIPTS / "briar-slack.py")
module = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = module
SPEC.loader.exec_module(module)


class ProxyTests(unittest.TestCase):
    def test_request_removes_all_advertised_tools(self):
        raw = json.dumps({"input": "chat", "tools": [{"type": "function"}],
                          "tool_choice": "required", "parallel_tool_calls": True}).encode()
        result = json.loads(module._conversation_request(raw, "/v1/responses"))
        self.assertEqual(result["tools"], [])
        self.assertEqual(result["tool_choice"], "none")
        self.assertFalse(result["parallel_tool_calls"])

    def test_compaction_omits_unsupported_tool_parameters(self):
        result = json.loads(module._conversation_request(
            b'{"input":"chat","tools":[{}]}', "/v1/responses/compact"))
        self.assertNotIn("tools", result)

    def test_prior_tool_history_and_unknown_types_are_refused(self):
        for kind in ("function_call", "custom_tool_call", "local_shell_call", "new_tool"):
            with self.subTest(kind=kind), self.assertRaises(module.BriarSlackError):
                module._conversation_request(json.dumps(
                    {"input": [{"type": kind}]}).encode(), "/v1/responses")

    def test_json_conversation_and_reasoning_pass(self):
        module._conversation_response(json.dumps({"type": "response", "output": [
            {"type": "reasoning", "summary": [{"type": "summary_text", "text": "why"}]},
            {"type": "message", "content": [{"type": "output_text", "text": "hello"}]}
        ]}).encode(), "application/json")

    def test_every_nonconversation_output_is_refused(self):
        for kind in ("function_call", "custom_tool_call", "computer_call", "mcp_call",
                     "local_shell_call", "web_search_call", "unknown_new_call"):
            with self.subTest(kind=kind), self.assertRaises(module.BriarSlackError):
                module._conversation_response(json.dumps(
                    {"output": [{"type": kind}]}).encode(), "application/json")

    def test_invalid_type_is_refused(self):
        for kind in ([], {}, None, 1):
            with self.subTest(kind=kind), self.assertRaises(module.BriarSlackError):
                module._conversation_response(json.dumps(
                    {"output": [{"type": kind}]}).encode(), "application/json")

    def test_stream_with_late_tool_call_releases_no_response_bytes(self):
        stream = (b'event: response.output_text.delta\ndata: {"type":"response.output_text.delta","delta":"hello"}\n\n'
                  b'event: response.output_item.added\ndata: {"type":"response.output_item.added","item":{"type":"function_call"}}\n\n')
        handler = object.__new__(module._CodexProxyHandler)
        handler.server = SimpleNamespace(proxy_token="synthetic", api_key="synthetic")
        handler.path = "/v1/responses"
        handler.headers = {"Authorization": "Bearer synthetic", "Content-Length": "16"}
        handler.rfile = io.BytesIO(b'{"input":"chat"}')
        handler.wfile = io.BytesIO()
        handler.send_response = mock.Mock()
        handler.send_header = mock.Mock()
        handler.end_headers = mock.Mock()
        upstream = mock.Mock(status=200)
        upstream.read.return_value = stream
        upstream.getheader.side_effect = lambda name: (
            "text/event-stream" if name == "Content-Type" else None)
        connection = mock.Mock()
        connection.getresponse.return_value = upstream
        with mock.patch.object(module.http.client, "HTTPSConnection", return_value=connection):
            handler.do_POST()
        handler.send_response.assert_called_once_with(502)
        self.assertEqual(handler.wfile.getvalue(), b"")
        sent = json.loads(connection.request.call_args.kwargs["body"])
        self.assertEqual(sent["tools"], [])
        connection.close.assert_called_once()

    def test_text_stream_passes_and_malformed_or_unknown_stream_stops(self):
        module._conversation_response(
            b'event: response.completed\ndata: {"type":"response.completed","response":{"output":[]}}\n\n',
            "text/event-stream")
        for raw in (b"data: bad\n\n", b"data: []\n\n", b"data: [DONE]\n\n",
                    b"event: response.new_tool.delta\ndata: {}\n\n", b"invalid framing"):
            with self.subTest(raw=raw), self.assertRaises((ValueError, module.BriarSlackError)):
                module._conversation_response(raw, "text/event-stream")


if __name__ == "__main__":
    unittest.main()

