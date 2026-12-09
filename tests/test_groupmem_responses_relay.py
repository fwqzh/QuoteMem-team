import json
from threading import Thread
import unittest
from urllib.error import HTTPError
from urllib.request import urlopen

from examples.groupmem_responses_relay import MODEL, OUTPUT_LIMIT, Relay, Route, bounded_request, restore_namespace, usage_from


class ResponsesRelayTests(unittest.TestCase):
    def test_model_discovery_does_not_publish_a_catalog(self):
        with Relay(None, "", RuntimeError) as server:
            server.routes["case"] = Route("case", "codex", frozenset(), 1)
            worker = Thread(target=server.serve_forever)
            worker.start()
            try:
                with self.assertRaises(HTTPError) as response:
                    urlopen(f"http://127.0.0.1:{server.server_port}/case/v1/models", timeout=3)
                with response.exception as error:
                    self.assertEqual(error.code, 404)
            finally:
                server.shutdown()
                worker.join()

    def test_allowlist_and_output_cap(self):
        payload = {"model": MODEL, "tools": [{"type": "function", "name": "archive_search"},
                                            {"type": "function", "name": "exec_command"},
                                            {"type": "web_search"}],
                   "store": True, "max_output_tokens": OUTPUT_LIMIT + 1}
        forwarded = bounded_request(payload, {"archive_search"})
        self.assertEqual(forwarded["tools"], [{"type": "function", "name": "archive_search"}])
        self.assertEqual(forwarded["max_output_tokens"], OUTPUT_LIMIT)
        self.assertFalse(forwarded["store"])

    def test_final_turn_disables_all_tools(self):
        route = Route("q", "codex", frozenset({"archive_search"}), 2)
        self.assertEqual(route.take_turn(), (1, True))
        self.assertEqual(route.take_turn(), (2, False))
        with self.assertRaises(ValueError):
            route.take_turn()
        forwarded = bounded_request({"model": MODEL, "tool_choice": "required"}, route.tools, permit_tools=False)
        self.assertEqual(forwarded["tool_choice"], "none")

    def test_stream_usage_and_truncation(self):
        body = b'data: {"type":"response.incomplete","response":{"usage":{"input_tokens":21,"output_tokens":33}}}\n\n'
        self.assertEqual(usage_from(body, True), {"prompt_tokens": 21, "completion_tokens": 33,
                                                 "prompt_tokens_details": {}})
        self.assertIsNone(usage_from(b'data: {"type":"response.in_progress"}\n\n', True))

    def test_archive_namespace_can_round_trip_through_a_flat_provider(self):
        provider_name = "mcp__archive__open_sources"
        payload = {"model": MODEL, "tools": [{"type": "namespace", "name": "mcp__archive", "tools": [
            {"type": "function", "name": "open_sources"}, {"type": "function", "name": "anything_else"},
        ]}], "input": [{"type": "function_call", "namespace": "mcp__archive", "name": "open_sources",
                        "call_id": "the-same-call"}]}
        flat = bounded_request(payload, {provider_name})
        self.assertEqual(flat["tools"], [{"type": "function", "name": provider_name}])
        self.assertEqual(flat["input"], [{"type": "function_call", "name": provider_name, "call_id": "the-same-call"}])
        event = ("data: " + json.dumps({"type": "response.output_item.done", "item": flat["input"][0]}) + "\n\n").encode()
        restored = restore_namespace(event, True, {provider_name}).decode()
        self.assertEqual(json.loads(restored[5:])["item"], payload["input"][0])
