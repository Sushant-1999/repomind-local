"""Offline tests for chat answers, request validation and access controls."""
from io import BytesIO
import json
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import answers
import chat_server as server
import localmodel
from safety import InputError, OperationError


class AnswerTest(unittest.TestCase):
    hits = [("bakery", "sender.go", 1, 1, 'func DispatchBread(){bus.Publish("bread.ready")}'),
            ("courier", "listener.go", 2, 2, 'func Register(){bus.Listen("bread.ready")}')]
    good = {"section": "Concepts", "text": "The bakery publishes an event via `DispatchBread`.",
            "sources": [1]}

    def test_keep_valid_paragraphs_only(self):
        bad = [{"section": "Unknown"}, {"sources": [True]}, {"sources": []}, {"sources": [3]},
               {"sources": [2]}, {"sources": [1, 2]}, {"text": "Calls `invented` in DispatchBread."},
               {"text": "DispatchBread [2]"}, {"text": "DispatchBread \033"}]
        raw = json.dumps({"blocks": [self.good, self.good] + [self.good | item for item in bad]})
        blocks, omitted = answers.parse(raw, self.hits)
        self.assertEqual(blocks, [self.good])
        self.assertEqual(omitted, len(bad))
        self.assertIn("Concepts\n\n" + self.good["text"] + " [1]", answers.render(blocks, omitted))

    def test_reject_unstructured_or_invalid_answers(self):
        for raw in ("", "Uncited", "{}", '["DispatchBread [1]"]', '{"blocks":[], "blocks":[]}',
                    '{"blocks":\nDispatchBread [1]', "DispatchBread [0]", "No source term [1]"):
            self.assertEqual(answers.parse(raw, self.hits)[0], [])
        with patch.object(localmodel, "check"), patch.object(localmodel, "chat", return_value="No citations"):
            with self.assertRaises(OperationError):
                answers.explain("What?", self.hits, "example")

    def test_follow_up_and_styles(self):
        history = [{"question": "Explain DispatchBread", "summary": "ModelGeneratedTerm"}]
        query = answers.contextual_query("Why?", history)
        self.assertIn("DispatchBread", query)
        self.assertNotIn("ModelGeneratedTerm", query)
        self.assertLessEqual(len(answers.contextual_query("ü"*797, history).encode()), 1600)
        for q, expected in (("HLD", "architecture"), ("first principles", "learn"),
                            ("low level", "deep"), ("debug", "debug")):
            self.assertEqual(answers.style_for(q, "auto"), expected)
            self.assertEqual(answers.style_for(q, "learn"), "learn")
        self.assertEqual(answers.overview_targets("Overview of bakery.", "auto", None, ["bakery"]), ["bakery"])
        with patch.object(localmodel, "check"), patch.object(localmodel, "chat",
                return_value=json.dumps({"blocks": [self.good]})) as chat:
            answers.explain("Why?", self.hits, "current evidence", "learn", history)
            messages = chat.call_args.args[0]
            self.assertIn("first principles", messages[0]["content"])
            self.assertIn("ModelGeneratedTerm", messages[1]["content"])
            self.assertIn("current evidence", messages[1]["content"])
            self.assertEqual(chat.call_args.kwargs["schema"], answers.schema(2))

    def test_fenced_json_and_matching_duplicate_citation(self):
        duplicate = self.good | {"text": self.good["text"] + " [1]"}
        response = "```json\n" + json.dumps({"blocks": [duplicate]}) + "\n```"
        self.assertEqual(answers.parse(response, self.hits), ([self.good], 0))
        wrong = self.good | {"text": self.good["text"] + " [2]"}
        self.assertEqual(answers.parse(json.dumps({"blocks": [wrong]}), self.hits), ([], 1))

    def test_repair_rechecks_assigned_sources_and_never_replays_bad_text(self):
        replies = ['{"blocks":[],"private":"discard me"}',
                   '{"source_1":"DispatchBread publishes bread.ready.", "source_2":"Uses `invented` in Register."}']
        with patch.object(localmodel, "check"), patch.object(localmodel, "chat", side_effect=replies) as chat:
            blocks, skipped = answers.explain("Explain the event", self.hits, "current evidence")
        self.assertEqual(chat.call_count, 2)
        self.assertNotIn("discard me", str(chat.call_args))
        self.assertIn("source_2", chat.call_args.kwargs["schema"]["properties"])
        self.assertEqual(skipped, 1)
        self.assertEqual([b["sources"] for b in blocks], [[1]])

    def test_no_retry_on_transport_error_or_partial_success(self):
        with patch.object(localmodel, "check"), patch.object(localmodel, "chat") as chat:
            chat.return_value = json.dumps({"blocks": [self.good, {}]})
            self.assertEqual(answers.explain("Why?", self.hits, "data"), ([self.good], 1))
            chat.assert_called_once()
            chat.reset_mock()
            chat.side_effect = OperationError("timeout")
            with self.assertRaisesRegex(OperationError, "timeout"):
                answers.explain("Why?", self.hits, "data")
            chat.assert_called_once()

    def test_named_scope_uses_most_recent_question_and_respects_picker(self):
        repos = ["demo-api", "demo-jobs", "demo-web"]
        history = [{"question": "Explain demo-api and demo-jobs", "summary": "demo-web"}]
        self.assertEqual(answers.overview_targets("Explain again", "auto", None, repos, history), repos[:2])
        self.assertEqual(answers.overview_targets("DEMO-web, demo-jobs.", "auto", None, repos, history), repos[1:])
        self.assertEqual(answers.overview_targets("Explain again", "architecture", repos[2], repos, history),
                         (repos[2],))


class RequestTest(unittest.TestCase):
    def setUp(self):
        self.app = SimpleNamespace(host="127.0.0.1:8765", origin="http://127.0.0.1:8765",
            state="state", repos={"bakery": "/private/path"}, lexical=False, token="random",
            gate=threading.Lock(), query=Mock(return_value={"blocks": []}))
        self.enterContext(patch.object(server, "state_path", return_value="state"))
        self.registry = self.enterContext(patch.object(server, "read_registry", return_value=self.app.repos))

    def request(self, path="/ask", method="POST", body=b'{"question":"Why?"}', **headers):
        req = {"Host": self.app.host, "Origin": self.app.origin, "X-RepoMind": self.app.token,
               "Content-Type": "application/json", "Content-Length": len(body)} | headers
        lines = [f"{method} {path} HTTP/1.0"] + [f"{k}: {v}" for k, v in req.items()]
        data = ("\r\n".join(lines) + "\r\n\r\n").encode() + body
        stream = BytesIO()
        conn = Mock()
        conn.makefile.return_value = BytesIO(data)
        conn.sendall.side_effect = stream.write
        server.Handler(conn, ("127.0.0.1", 1234), self.app)
        head, body = stream.getvalue().split(b"\r\n\r\n", 1)
        self.assertIn(b"Cache-Control: no-store", head)
        self.assertIn(b"frame-ancestors 'none'", head)
        self.assertNotIn(b"/private/path", body)
        return int(head.split()[1]), body

    def test_session_assets_and_query(self):
        for path in server.ASSETS:
            self.assertEqual(self.request(path, "GET")[0], 200)
        self.assertEqual(self.request("/../repomind.py", "GET")[0], 404)
        self.assertEqual(json.loads(self.request("/session")[1]), {"repos": ["bakery"], "lexical": False})
        self.assertEqual(self.request()[0], 200)
        self.assertEqual(self.app.query.call_args.args[-1]["question"], "Why?")

    def test_reject_unauthorized_or_invalid_requests(self):
        for header in ("Host", "Origin", "X-RepoMind"):
            self.assertEqual(self.request(**{header: "wrong"})[0], 403)
        self.assertEqual(self.request("/unknown")[0], 404)
        for header in ({"Transfer-Encoding": "chunked"}, {"Content-Type": "text/plain"},
                       {"Content-Length": server.MAX_REQUEST+1}):
            self.assertEqual(self.request(**header)[0], 400)
        for body in (b"garbage", b"[]", b'{"question":""}'):
            self.assertEqual(self.request(body=body)[0], 400)
        for invalid in ({"repo": "unknown"}, {"history": [{}]*4}, {"history": [{}]},
                        {"style": []}, {"question": "ü"*801}):
            with self.assertRaises(InputError):
                server.validate({"question": "Why?"} | invalid, self.app.repos)
        self.app.query.assert_not_called()

    def test_busy_changed_registry_and_error_handling(self):
        with self.app.gate:
            self.assertEqual(self.request()[0], 409)
        self.app.query.side_effect = OSError("/private/path")
        self.assertEqual(self.request()[0], 500)
        self.assertFalse(self.app.gate.locked())
        self.registry.return_value = {}
        self.assertEqual(self.request()[0], 400)
        self.app.query.assert_called_once()
