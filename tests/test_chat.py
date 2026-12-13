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
            self.assertEqual(chat.call_args_list[0].kwargs["schema"], answers.schema(2))
            self.assertEqual(chat.call_count, 2)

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

    def test_no_retry_on_transport_error_or_quick_partial_success(self):
        with patch.object(localmodel, "check"), patch.object(localmodel, "chat") as chat:
            chat.return_value = json.dumps({"blocks": [self.good, {}]})
            self.assertEqual(answers.explain("Why?", self.hits, "data", detailed=False), ([self.good], 1))
            chat.assert_called_once()
            chat.reset_mock()
            chat.side_effect = OperationError("timeout")
            with self.assertRaisesRegex(OperationError, "timeout"):
                answers.explain("Why?", self.hits, "data")
            chat.assert_called_once()

    def test_repair_missing_section_without_replaying_rejected_claim(self):
        bad = dict(section="Execution flow", text="Register calls `fakeMarker`.", sources=[2])
        flow = dict(section="Execution flow", text="Register listens for bread.ready.", sources=[2])
        first = json.dumps({"blocks": [self.good, bad]})
        second = json.dumps({"blocks": [self.good, flow, flow]})
        stats = {}
        with patch.object(localmodel, "check"), patch.object(localmodel, "chat", side_effect=[first, second]) as chat:
            blocks, omitted = answers.explain("How does delivery work?", self.hits, "data", "architecture",
                                               targets=["bakery", "courier"], stats=stats)
        self.assertEqual(blocks, [self.good, flow])
        self.assertEqual((omitted, stats["added"], stats["rejected"]), (0, 1, 1))
        self.assertEqual(stats["passes"], 2)
        self.assertNotIn("fakeMarker", str(chat.call_args))
        self.assertIn("previously uncited excerpt IDs [2]", str(chat.call_args))
        self.assertTrue(chat.call_args_list[0].kwargs["warm"])
        self.assertFalse(chat.call_args.kwargs["warm"])

    def test_only_valid_new_content_is_added(self):
        first = json.dumps({"blocks": [self.good, self.good | {"section": "Example", "sources": [9]}]})
        for reply in (OperationError("timeout"), '{"blocks":[]}', first, "bad data"):
            stats = {}
            with patch.object(localmodel, "check"), patch.object(localmodel, "chat", side_effect=[first, reply]):
                blocks, omitted = answers.explain("Explain this", self.hits, "data", "learn", stats=stats)
            self.assertEqual((blocks, omitted), ([self.good], 1))
            self.assertIn("Example", stats["gaps"])
            self.assertEqual(stats["passes"], 2)

    def test_inline_matching_markers_and_invalid_source_ids(self):
        item = dict(section="Execution flow", sources=[1, 2],
                    text="DispatchBread [1] and Register [2] both use bread.ready.")
        blocks, omitted = answers.parse(json.dumps({"blocks": [item]}), self.hits)
        self.assertEqual(omitted, 0)
        self.assertEqual(blocks[0]["text"], "DispatchBread and Register both use bread.ready.")
        item["text"] += " [9]"
        self.assertEqual(answers.parse(json.dumps({"blocks": [item]}), self.hits), ([], 1))

    def test_array_index_in_quote_is_checked_as_code(self):
        hits = [("api", "main.go", 1, 1, "return items[0]")]
        item = dict(section="Implementation", sources=[1], text="The first element is `items[0]`.")
        self.assertEqual(answers.parse(json.dumps({"blocks": [item]}), hits), ([item], 0))
        item["text"] = "The second element is `items[1]`."
        self.assertEqual(answers.parse(json.dumps({"blocks": [item]}), hits), ([], 1))

    def test_unrelated_addition_does_not_resolve_a_dropped_claim(self):
        bad = dict(section="Example", text="Register calls `missing`.", sources=[2])
        other = dict(section="Example", text="The bakery publishes bread.ready.", sources=[1])
        replies = [json.dumps({"blocks": [self.good, bad]}), json.dumps({"blocks": [other]})]
        with patch.object(localmodel, "check"), patch.object(localmodel, "chat", side_effect=replies):
            blocks, omitted = answers.explain("Explain", self.hits, "evidence", "learn")
        self.assertEqual(blocks, [self.good, other])
        self.assertEqual(omitted, 1)

    def test_named_scope_uses_most_recent_question_and_respects_picker(self):
        repos = ["demo-api", "demo-jobs", "demo-web"]
        history = [{"question": "Explain demo-api and demo-jobs", "summary": "demo-web"}]
        self.assertEqual(answers.overview_targets("Explain again", "auto", None, repos, history), repos[:2])
        self.assertEqual(answers.overview_targets("DEMO-web, demo-jobs.", "auto", None, repos, history), repos[1:])
        self.assertEqual(answers.overview_targets("Explain again", "architecture", repos[2], repos, history),
                         (repos[2],))

    def test_new_service_clears_old_questions_and_summaries(self):
        repos = ["demo-api", "demo-jobs", "demo-web"]
        history = [dict(question=q, summary="generated") for q in
                   ("Describe demo-jobs and demo-api", "Go deeper", "Explain demo-web")]
        self.assertEqual(answers.related_history("Why?", history, repos), history[-1:])
        self.assertEqual(answers.related_history("Now demo-jobs", history, repos), [])
        self.assertEqual(answers.overview_targets("Go deeper", "learn", None, repos, history), ["demo-web"])
        self.assertEqual(answers.overview_targets("Explain demo-api", "learn", None, repos), ["demo-api"])

    def test_flow_schema_covers_both_levels_in_teaching_mode(self):
        question = "Teach me the end to end flow of bakery with high and low diagrams"
        self.assertEqual(answers.plan_for(question, "learn", True, ["bakery"]), answers.WALKTHROUGH)
        self.assertEqual(answers.plan_for(question, "learn", False, ["bakery"]), ())
        result = {section: [dict(text="DispatchBread " + section, sources=[1])] for section in answers.WALKTHROUGH}
        stats = {}
        with patch.object(localmodel, "check"), patch.object(localmodel, "chat", return_value=json.dumps(result)) as chat:
            blocks, skipped = answers.explain(question, self.hits, "data", "learn", targets=["bakery"], stats=stats)
        self.assertEqual(tuple(b["section"] for b in blocks), answers.WALKTHROUGH)
        self.assertEqual(skipped, 0)
        self.assertEqual(stats["gaps"], [])
        chat.assert_called_once()
        self.assertEqual(chat.call_args.kwargs["schema"]["required"], list(answers.WALKTHROUGH))
        result["Example"][0]["text"] = "DispatchBread uses `invented`."
        result["Limits"][0]["sources"] = [99]
        self.assertEqual(answers.parse(json.dumps(result), self.hits)[1], 2)

    def test_near_duplicate_paragraphs_drop_without_rejecting_new_details(self):
        detail = "DispatchBread sends the order to a topic so a worker may receive it later"
        blocks = [self.good | {"text": detail + end} for end in
                  (".", " on.", " when it subscribes to the same topic and a broker routes the message.")]
        accepted, skipped = answers.parse(json.dumps({"blocks": blocks}), self.hits)
        self.assertEqual(accepted, [blocks[0], blocks[-1]])
        self.assertEqual(skipped, 0)


class RequestTest(unittest.TestCase):
    def setUp(self):
        self.app = SimpleNamespace(host="127.0.0.1:8765", origin="http://127.0.0.1:8765",
            state="state", repos={"bakery": "/private/path"}, lexical=False, token="random",
            model=localmodel.chat_model(), gate=threading.Lock(), query=Mock(return_value={"blocks": []}))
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
        self.assertEqual(json.loads(self.request("/session")[1]),
                         {"repos": ["bakery"], "lexical": False, "model": localmodel.chat_model(),
                          "requested": localmodel.chat_model()})
        self.assertEqual(self.request()[0], 200)
        self.assertEqual(self.app.query.call_args.args[-1]["question"], "Why?")

    def test_session_uses_local_fallback_and_ignores_client_model_override(self):
        self.app.model = localmodel.CHAT
        with patch.object(localmodel, "chat_model", return_value="gemma4:26b"):
            session = json.loads(self.request("/session")[1])
            self.assertEqual((session["requested"], session["model"]), ("gemma4:26b", localmodel.CHAT))
            self.assertEqual(self.request(body=b'{"question":"Explain","diagrams":"off","model":"other"}')[0], 200)
        request = self.app.query.call_args.args[-1]
        self.assertEqual(request["model"], localmodel.CHAT)
        self.assertEqual(request["diagrams"], "off")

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
                        {"style": []}, {"quality": "invalid"}, {"diagrams": True}, {"question": "ü"*801}):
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

    def test_stream_sends_only_authorized_preview_then_answer(self):
        def query(*args, preview):
            data = {"hits": ["source"], "blocks": [], "diagram": {"system": []}}
            preview(data)
            self.assertTrue(self.app.gate.locked())
            preview({"blocks": ["first"]})
            return data | {"blocks": ["ok"]}

        self.app.query.side_effect = query
        headers = dict(Accept="application/x-ndjson")
        self.assertEqual(self.request(**headers, Origin="wrong")[0], 403)
        self.app.query.assert_not_called()
        status, body = self.request(**headers)
        self.assertEqual(status, 200)
        preview, partial, final = map(json.loads, body.splitlines())
        self.assertEqual(preview["preview"]["hits"], ["source"])
        self.assertEqual(partial, {"partial": {"blocks": ["first"]}})
        self.assertEqual(final, {"answer": {"blocks": ["ok"]}})
        self.assertFalse(self.app.gate.locked())

    def test_stream_error_preserves_preview_and_releases_gate(self):
        def query(*args, preview):
            preview({"hits": []})
            raise OSError("/private/path")

        self.app.query.side_effect = query
        _, body = self.request(Accept="application/x-ndjson")
        preview, final = map(json.loads, body.splitlines())
        self.assertIn("preview", preview)
        self.assertIn("error", final)
        self.assertFalse(self.app.gate.locked())


class CoverageTest(unittest.TestCase):
    def test_comparison_excludes_diagrams_from_prose_scores(self):
        from contextlib import redirect_stdout
        from io import StringIO
        from benchmark import architecture_report

        report = StringIO()
        with redirect_stdout(report):
            architecture_report("[1] bakery/main.go:1-4\n  bakery — bread.ready ⇢ courier  [1]\n"
                                "=== gemma4:12b ===\nLimits\nNo connection shown.\n"
                                "=== gemma4:26b ===\nExample\nDispatchBread sends bread.ready [1]\n")
        self.assertIn("0/3 services cited · 0/2 event names", report.getvalue())
        self.assertIn("1/3 services cited · 1/2 event names", report.getvalue())

    def test_architecture_report_grades_answer_separately_from_retrieval(self):
        from contextlib import redirect_stdout
        from io import StringIO
        from benchmark import architecture_report

        refs = "[1] bakery/publish.go:1-3\n[2] courier/receive.go:1-4\n[3] receipts/save.go:2-3\n"
        report = StringIO()
        with redirect_stdout(report):
            architecture_report(refs + "Answer\nbakery publishes bread.ready [1]")
        self.assertIn("1/3 services cited · 1/2 event names · 0/4 teaching sections", report.getvalue())
        report = StringIO()
        with redirect_stdout(report):
            architecture_report(refs + "Concepts\nEvent bread.ready [1]\nExecution flow\nListen [2]\n"
                                "Example\ndelivery.done [3]\nLimits\nMissing wiring [2]")
        self.assertIn("3/3 services cited · 2/2 event names · 4/4 teaching sections", report.getvalue())


class TeachingTest(unittest.TestCase):
    question = ("Teach me the bakery service from scratch. Explain the business problem. "
                "Show high level and low level diagrams. Explain application startup and trace a request.")

    def test_text_only_wins_over_earlier_diagram_even_in_deep_and_architecture(self):
        for ending in ("only theory dont give diagram", "Please don’t give me diagrams",
                       "No diagrams", "without a high-level diagram", "Text only", "theory only",
                       "do not include any flow charts", "don't draw a diagram"):
            for style in ("deep", "architecture", "auto"):
                q = self.question + "\n" + ending
                self.assertTrue(answers.needs_overview(q, style, ["bakery"]))
                self.assertFalse(answers.wants_map(q, style, ["bakery", "courier"], "on"), ending)
        self.assertTrue(answers.wants_map("I have no knowledge, show me a diagram", "deep"))
        self.assertTrue(answers.wants_map("Show an architecture map, not only theory", "deep"))
        self.assertFalse(answers.wants_map(self.question, "deep", preference="off"))
        self.assertFalse(answers.wants_map("Explain architecture", "architecture"))
        self.assertTrue(answers.wants_map("Explain architecture", "deep", preference="on"))

    def test_onboarding_spends_first_pass_on_concepts_then_traces_the_request(self):
        hits = [("bakery", "routes.go", 1, 1, 'router.POST("/orders", SubmitOrder)')]
        events = []

        def generate(messages, **kwargs):
            keys = kwargs["schema"]["required"]
            self.assertIn("SubmitOrder", messages[1]["content"])
            self.assertIn("without jargon", messages[0]["content"])
            events.append(keys)
            concepts = ("A route tells the server where to send a particular kind of request. "
                        "Here SubmitOrder is registered in advance. No order is submitted until "
                        "a client sends a matching request and the server invokes the handler.")
            return json.dumps({key: [{"text": concepts if key == "Concepts" else "SubmitOrder " + key,
                                     "sources": [1]}] for key in keys})

        def partial(data):
            events.append([b["section"] for b in data["blocks"]])
        with patch.object(localmodel, "check"), patch.object(localmodel, "chat", side_effect=generate):
            blocks, skipped = answers.explain(self.question, hits, "data", "deep", progress=partial)
        self.assertEqual(events[:2], [["Purpose", "Concepts", "Architecture", "Startup"]]*2)
        self.assertEqual(events[2], list(answers.ONBOARDING[4:]))
        self.assertEqual([b["section"] for b in blocks], list(answers.ONBOARDING))
        self.assertEqual(skipped, 0)

    def test_prose_only_keeps_startup_and_failure_topics_and_reports_missing_example(self):
        question = self.question + " Explain state changes and failure handling. Please give only theory dont give diagram"
        hits = [("bakery", "routes.go", 1, 1, 'router.POST("/orders", SubmitOrder)')]
        stats = {}
        first = {"Purpose": [dict(text="SubmitOrder receives orders.", sources=[1])],
                 "Concepts": [dict(text="SubmitOrder is a handler.", sources=[1])]}
        last = {"Failure paths": [dict(text="SubmitOrder shows no failure handling here.", sources=[1])],
                "Example": [dict(text="SubmitOrder calls `InventedMethod`.", sources=[1])]}
        with patch.object(localmodel, "check"), patch.object(localmodel, "chat",
                side_effect=map(json.dumps, (first, last))) as chat:
            blocks, omitted = answers.explain(question, hits, "data", "deep", stats=stats)
        self.assertFalse(answers.wants_map(question, "deep"))
        initial, followup = chat.call_args_list
        for call in (initial, followup):
            self.assertIn("theory only", call.args[0][0]["content"])
        self.assertIn("Startup", initial.kwargs["schema"]["required"])
        self.assertIn("Failure paths", followup.kwargs["schema"]["required"])
        self.assertIn("Concepts", followup.kwargs["schema"]["required"])
        self.assertEqual(stats["lesson_gaps"], ["Example"])
        self.assertEqual(omitted, 1)
        self.assertIn("Quoted code missing", stats["second_reasons"][0])
        self.assertNotIn("InventedMethod", str(stats))
        self.assertEqual(len(blocks), 3)

    def test_coverage_requires_real_cited_prose_and_no_diagrams(self):
        from benchmark import lesson_report
        from contextlib import redirect_stdout
        from io import StringIO
        refs = "[1] bakery/main.go:1-5\n"
        prose = " ".join(["A publisher sends an order and keeps working."] * 5)
        answer = refs + "".join(f"{s}\n{prose} [1]\n" for s in ("Purpose", "Concepts", "Example"))
        with redirect_stdout(StringIO()):
            self.assertTrue(lesson_report(answer))
            for bad in (refs, answer+"Service map\n", answer.replace("Concepts", "Implementation"),
                        answer.replace(" [1]", " [4]"), answer.replace(prose, "Short.")):
                self.assertFalse(lesson_report(bad))
