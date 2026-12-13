import http.client
from io import BytesIO
import json
import os
import unittest
from unittest.mock import Mock, patch

import localmodel as lm
from safety import OperationError


class ModelTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, REPOMIND_CHAT_MODEL=lm.CHAT))
        self.factory = self.enterContext(patch.object(http.client, "HTTPConnection"))
        self.conn = self.factory.return_value

    def reply(self, body, status=200, length=None, mime="application/json"):
        data = f"HTTP/1.1 {status} Test\r\nContent-Type: {mime}\r\n"
        if length is not None:
            data += f"Content-Length: {length}\r\n"
        sock = Mock()
        sock.makefile.return_value = BytesIO(data.encode() + b"\r\n" + body)
        reply = http.client.HTTPResponse(sock)
        reply.begin()
        self.conn.getresponse.return_value = reply

    def test_fixed_endpoint_and_local_inventory(self):
        body = json.dumps({"models": [{"name": tag, "digest": "id"} for tag in (lm.CHAT, lm.EMBED)]}).encode()
        self.reply(body, length=len(body))
        self.assertEqual(lm.check(chat=True), "id")
        self.factory.assert_called_once_with("127.0.0.1", 11434, timeout=5)
        self.assertEqual(self.conn.request.call_args.args[:2], ("GET", "/api/tags"))
        self.conn.close.assert_called_once()

    def test_model_selection_checks_local_inventory_and_response_tag(self):
        with patch.dict(os.environ, REPOMIND_CHAT_MODEL="gemma4:26b"):
            models = [{"name": lm.EMBED, "digest": "v1"}, {"name": "gemma4:26b", "digest": "v2"}]
            for invalid in (models[:1], models[:1] + [dict(models[1], remote_host="remote")]):
                with patch.object(lm, "api", return_value={"models": invalid}), self.assertRaises(OperationError):
                    lm.check(chat=True)
            with patch.object(lm, "api", return_value={"models": models}):
                self.assertEqual(lm.check(chat=True), "v1")
            response = {"model": "gemma4:26b", "done": True, "message": {"content": "ok"}}
            with patch.object(lm, "api", return_value=response) as api:
                self.assertEqual(lm.chat([]), "ok")
                self.assertEqual(api.call_args.args[1]["model"], "gemma4:26b")
                with self.assertRaisesRegex(OperationError, "mismatch"):
                    lm.chat([], model=lm.CHAT)
        with patch.dict(os.environ, REPOMIND_CHAT_MODEL="unknown:cloud"):
            with self.assertRaises(OperationError):
                lm.check(chat=True)
            with self.assertRaises(OperationError):
                lm.chat([])
        self.factory.assert_not_called()

    def test_redirect_errors_and_redaction(self):
        for status in (301, 307, 400, 404, 500, 503):
            self.reply(b"private-marker", status)
            with self.assertRaises(OperationError) as error:
                lm.api("tags")
            self.assertNotIn("private-marker", str(error.exception))
        self.assertEqual(self.conn.request.call_count, 6)

    def test_protocol_errors(self):
        for value in (b'{"models":1,"models":[]}', b'{"error":"private-marker"}',
                      b'{"data":NaN}', b"[]", b"\xff", b"{"):
            self.reply(value)
            with self.assertRaises(OperationError):
                lm.api("tags")
        for length in (1, 4, -1, 9999999):
            self.reply(b"{}", length=length)
            with self.assertRaises(OperationError):
                lm.api("tags")
        self.reply(b"{}", mime="text/html")
        with self.assertRaises(OperationError):
            lm.api("tags")

    def test_unannounced_oversized_response(self):
        self.reply(b"{}     ")
        with patch.dict(lm.LIMITS, tags=(4, 10)), self.assertRaises(OperationError):
            lm.api("tags")

    def test_timeout_and_interrupt_close_connection(self):
        for error in (TimeoutError(), ConnectionResetError(), KeyboardInterrupt()):
            self.conn.getresponse.side_effect = error
            with self.assertRaises(KeyboardInterrupt if isinstance(error, KeyboardInterrupt) else OperationError):
                lm.api("tags")
        self.assertEqual(self.conn.close.call_count, 3)

    def test_inventory_validation(self):
        item = {"name": lm.EMBED, "digest": "id"}
        for models in (None, [], [None], [item, item], [dict(item, remote_model="cloud")],
                       [dict(item, digest=False)]):
            with patch.object(lm, "api", return_value={"models": models}), self.assertRaises(OperationError):
                lm.check()

    def test_embedding_limits_and_normalization(self):
        for vectors in ([[1], [1, 2]], [[False], [1]], [[None], [1]], [[], []]):
            with patch.object(lm, "api", return_value={"embeddings": vectors}), self.assertRaises(OperationError):
                lm.embed(["a", "b"])
        for inputs in (["a"]*17, [], [" "], ["a" * 600000]):
            with self.assertRaises(OperationError):
                lm.embed(inputs)
        self.factory.assert_not_called()
        self.reply(b'{"embeddings":[[3,4]]}')
        value = lm.embed(["a"], release=True)
        self.assertAlmostEqual(memoryview(value[0]).cast("f")[0], 0.6)
        self.assertEqual(json.loads(self.conn.request.call_args.args[2])["keep_alive"], 0)

    def test_chat_protocol(self):
        for msg in ({}, {"done": False}, {"done": True, "message": {"content": 42}},
                    {"done": True, "message": {"content": "ok"}, "done_reason": "length"}):
            with patch.object(lm, "api", return_value=msg), self.assertRaises(OperationError):
                lm.generate("hello", system="test", schema={"type": "object"})
        self.reply(b'{"done":true,"message":{"content":"answer [1]"}}')
        self.assertEqual(lm.generate("hello", system="test", schema={"type": "object"}), "answer [1]")
        payload = json.loads(self.conn.request.call_args.args[2])
        self.assertEqual(payload["options"]["num_ctx"], 16384)
        self.assertEqual(payload["format"], {"type": "object"})
        self.assertEqual(payload["options"]["num_predict"], 2200)
        self.assertFalse(payload["stream"])

    def test_chat_requests_final_answer_and_ignores_thinking(self):
        self.reply(b'{"model":"gemma4:12b","done":true,"done_reason":"stop",'
                   b'"message":{"role":"assistant","thinking":"private-marker","content":"OK [1]"}}')
        self.assertEqual(lm.generate("question", system="test", schema={"type": "object"}), "OK [1]")
        payload = json.loads(self.conn.request.call_args.args[2])
        self.assertIs(payload["think"], False)
        self.assertEqual(payload["keep_alive"], 0)

    def test_chat_failure_diagnostics_are_specific_and_redacted(self):
        message = {"role": "assistant", "content": "private-marker"}
        cases = [
            ({"model": "private-marker"}, "model mismatch"),
            ({"done": False}, "completion"),
            ({"done_reason": "length"}, "token limit"),
            ({"message": None}, "assistant message"),
            ({"message": dict(message, role="private-marker")}, "assistant message"),
            ({"message": dict(message, tool_calls=["private-marker"])}, "tool request"),
            ({"message": {"content": "", "thinking": "private-marker"}}, "without a final answer"),
            ({"message": {"content": " "}}, "empty chat content"),
            ({"message": {"content": ["private-marker"]}}, "content type"),
        ]
        for fields, reason in cases:
            with self.subTest(reason=reason):
                response = {"done": True, "message": message, **fields}
                with patch.object(lm, "api", return_value=response), self.assertRaises(OperationError) as err:
                    lm.generate("private-marker", system="test", schema={"type": "object"})
                self.assertIn(reason, str(err.exception))
                self.assertNotIn("private-marker", str(err.exception))

    def test_doctor_has_a_separate_minimal_chat_probe(self):
        self.reply(b'{"done":true,"message":{"content":"5"}}')
        lm.check_chat()
        payload = json.loads(self.conn.request.call_args.args[2])
        self.assertIs(payload["think"], False)
        self.assertEqual([m["role"] for m in payload["messages"]], ["user"])
        self.assertIn("2 + 3", payload["messages"][0]["content"])
        self.reply(b'{"done":true,"message":{"content":"private-marker"}}')
        with self.assertRaisesRegex(OperationError, "arithmetic check") as err:
            lm.check_chat()
        self.assertNotIn("private-marker", str(err.exception))

    def test_warm_model_and_private_numeric_profile(self):
        self.reply(b'{"done":true,"message":{"content":"private-marker"},"eval_count":12,'
                   b'"eval_duration":123456,"load_duration":true,"prompt_eval_duration":-1}')
        stats = {"eval_count": 5}
        lm.chat([], warm=True, stats=stats)
        payload = json.loads(self.conn.request.call_args.args[2])
        self.assertEqual(payload["keep_alive"], "60s")
        self.assertEqual(stats, {"eval_count": 17, "eval_duration": 123456})

    def test_select_chat_uses_only_known_local_models(self):
        inventory = [{"name": name, "digest": "v1"} for name in (lm.EMBED, lm.CHAT)]
        large = {"name": "gemma4:26b", "digest": "v2"}
        for extra in ([], [dict(large, remote_model="remote")], [dict(large, digest="")]):
            with patch.object(lm, "api", return_value={"models": inventory + extra}) as api:
                self.assertEqual(lm.select_chat("gemma4:26b"), lm.CHAT)
                with self.assertRaises(lm.UnavailableModel):
                    lm.check(chat=True, model="gemma4:26b")
                self.assertTrue(all(c.args == ("tags",) for c in api.call_args_list))
        with patch.object(lm, "api", return_value={"models": inventory + [large]}):
            self.assertEqual(lm.select_chat("gemma4:26b"), "gemma4:26b")
        with patch.object(lm, "api", return_value={"models": inventory[:1]}):
            with self.assertRaisesRegex(OperationError, "No usable local chat model"):
                lm.select_chat("gemma4:26b")
        with patch.object(lm, "api", return_value={"models": inventory[1:]}) as api:
            with self.assertRaisesRegex(OperationError, lm.EMBED):
                lm.select_chat("gemma4:26b")
            api.assert_called_once_with("tags")
        with patch.object(lm, "api", side_effect=OperationError("timeout")) as api:
            with self.assertRaisesRegex(OperationError, "timeout"):
                lm.select_chat("gemma4:26b")
            api.assert_called_once_with("tags")
