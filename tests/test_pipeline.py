"""Offline integration tests with temporary repositories and simulated vectors."""
from contextlib import closing, redirect_stdout
from io import StringIO
import os
from pathlib import Path
import sqlite3
import struct
import tempfile
import unittest
from unittest.mock import patch

import evidence
import repomind as rm
import safety


class PipelineTest(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.state = self.base / "state"
        self.repos = {}
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("network")))
        self.enterContext(redirect_stdout(StringIO()))
        for name in ("orders", "fulfillment", "mail"):
            path = self.base / name
            rm.git(self.base, "init", "-q", "--template=", str(path))
            self.repos[name] = str(path)
        self.first = self.track("orders", "api/create.go",
            'package api\nfunc CreateOrder(){ bus.Publish("order.ready", 1) }\n')
        self.track("fulfillment", "ship.go",
            'package ship\nfunc Ship(){ bus.Subscribe("order.ready", run); bus.Send("mail.ready", 1) }\n')
        self.last = self.track("mail", "mail.go",
            'package mail\nfunc Notify(){ bus.Listen("mail.ready", send) }\n')
        self.db = self.enterContext(closing(rm.open_db(self.state, True)))

    def track(self, repo, rel, text):
        root = Path(self.repos[repo])
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        rm.git(root, "add", "--", rel)
        return path

    def sync(self, **options):
        rm.sync(self.db, self.repos, self.state, True, **options)

    def test_metadata_fast_path_and_full_rehash(self):
        self.sync()
        with patch.object(rm, "read_source", wraps=rm.read_source) as read:
            self.sync()
            self.assertEqual(read.call_count, 3)
            self.assertTrue(all(c.kwargs.get("metadata") for c in read.call_args_list))
            read.reset_mock()
            self.sync(full=True)
            self.assertEqual(read.call_count, 6)
        before = self.first.stat()
        self.first.write_text(self.first.read_text().replace("CreateOrder", "UpdateOrder"))
        os.utime(self.first, ns=(before.st_atime_ns, before.st_mtime_ns))
        self.sync()
        self.assertTrue(rm.retrieve(self.db, "UpdateOrder", True))
        self.assertFalse(rm.retrieve(self.db, "CreateOrder", True))

    def test_prune_sorted_gaps_and_sensitive_changes(self):
        paths = [self.track("orders", f"{c}.py", "def send(): pass") for c in "abcdz"]
        self.sync()
        for index in (0, 2, 4):
            paths[index].unlink()
        self.first.write_text('password = "synthetic"')
        self.sync()
        self.assertEqual(self.db.execute(
            "SELECT path FROM files WHERE repo='orders' ORDER BY path").fetchall(), [("b.py",), ("d.py",)])
        rm.verify(self.db)

    def test_rebuild_interruption_and_recovery(self):
        self.sync()
        with patch.object(rm, "source", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            self.sync(rebuild=True)
        self.assertTrue(rm.retrieve(self.db, "CreateOrder", True))
        with self.db:
            self.db.execute("DELETE FROM fts")
        with self.assertRaises(rm.OperationError):
            rm.verify(self.db)
        self.sync(rebuild=True)
        rm.verify(self.db)
        self.assertTrue(rm.retrieve(self.db, "CreateOrder", True))

    def test_migrate_unversioned_and_reject_future(self):
        path = safety.database_path(self.state, False)
        with closing(sqlite3.connect(path)) as old:
            old.executescript("""
                CREATE TABLE files(repo TEXT,path TEXT,hash TEXT,PRIMARY KEY(repo,path));
                INSERT INTO files VALUES ('orders','api/create.go','old');
            """)
        with closing(rm.open_db(self.state, False)) as upgraded:
            self.assertEqual(upgraded.execute("PRAGMA user_version").fetchone(), (1,))
            self.assertEqual(upgraded.execute("SELECT hash,stamp FROM files").fetchone(), ("old", None))
            upgraded.execute("PRAGMA user_version=999")
        with self.assertRaises(rm.OperationError):
            rm.open_db(self.state, False)

    def test_bad_migration_rolls_back(self):
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("CREATE TABLE embedding_keys(bad)")
            with self.assertRaises(sqlite3.Error):
                rm.migrate(db)
            self.assertFalse(db.in_transaction)
            self.assertEqual(db.execute("PRAGMA user_version").fetchone(), (0,))
            self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE name='chunks'").fetchone())

    def test_cache_reuses_unchanged_chunks_and_expires_removed_vectors(self):
        path = self.track("orders", "long.py", "".join(f"value{i} = {i}\n" for i in range(150)))
        vector = struct.pack("<ff", 0, 1)
        with closing(rm.open_db(self.state, False)) as db, patch.object(rm.llm, "check", return_value="v1"), \
                patch.object(rm.llm, "embed", side_effect=lambda batch: [vector]*len(batch)) as embed:
            rm.sync(db, self.repos, self.state, False)
            embed.reset_mock()
            path.write_text(path.read_text().replace("value0 =", "changed ="))
            rm.sync(db, self.repos, self.state, False)
            self.assertEqual(embed.call_count, 1)
            self.assertEqual(len(embed.call_args.args[0]), 1)
            path.unlink()
            rm.sync(db, self.repos, self.state, False)
            self.assertEqual(db.execute("SELECT count(*) FROM chunks").fetchone(),
                             db.execute("SELECT count(*) FROM embedding_keys").fetchone())
            rm.verify(db)

    def test_graph_scope_and_bounded_investigation(self):
        self.sync()
        trail = []
        hits = rm.retrieve(self.db, "CreateOrder", True, hops=1, trail=trail)
        self.assertEqual({h[0] for h in hits}, {"orders", "fulfillment"})
        self.assertIn("produces order.ready", trail[0])
        trail = []
        hits = rm.retrieve(self.db, "CreateOrder", True, hops=4, trail=trail)
        self.assertEqual({h[0] for h in hits}, set(self.repos))
        self.assertTrue(any("Step 2" in step and "mail/mail.go:" in step for step in trail))
        scoped = list(evidence.graph(self.db, "order.ready", "orders", 20))
        self.assertTrue(scoped)
        self.assertTrue(all(row.startswith("orders/") for row in scoped))
        self.assertEqual(len(rm.retrieve(self.db, "CreateOrder", True, "orders", hops=4)), 1)

    def test_qualified_symbol_and_summary(self):
        self.sync()
        summary = "\n".join(evidence.overview(self.db, "orders"))
        self.assertIn("api  1 files", summary)
        self.assertIn("order.ready  orders/api/create.go:", summary)
        if rm.engine_available():
            hits = rm.retrieve(self.db, "api.CreateOrder", True, top=1)
            self.assertEqual(hits[0][:4], ("orders", "api/create.go", 2, 2))

    def test_database_and_config_evidence(self):
        self.track("orders", "store.py", 'db.exec("INSERT INTO orders VALUES (1)")\n')
        self.track("mail", "read.py", 'db.query("SELECT id FROM orders")\ngetenv("REGION")\n')
        self.sync()
        graph = "\n".join(evidence.graph(self.db, "orders", None, 10))
        self.assertIn("reads  orders", graph)
        self.assertIn("writes  orders", graph)
        self.assertIn("config  REGION", next(evidence.graph(self.db, "REGION", "mail", 1)))

    def test_live_evidence_and_claim_checks(self):
        self.sync()
        hits = rm.retrieve(self.db, "CreateOrder", True, top=1)
        rm.check_sources(hits, self.repos)
        evidence.verify_claims("Calls `Publish` [1].", hits)
        for bad in ("Uncited\nClaim [1]", "Claim [2]", "Uses `invented` [1]", "Claim [0] [1]"):
            with self.assertRaises(rm.OperationError):
                evidence.verify_claims(bad, hits)
        self.first.write_text("package api\n")
        with self.assertRaises(rm.OperationError):
            rm.check_sources(hits, self.repos)

    def test_context_overlap_and_utf8_budget(self):
        rows = [("r", "a.py", 1, 3, "x\ny\nz"), ("r", "a.py", 3, 4, "z\nu"),
                ("r", "b.py", 1, 1, "ü"*50)]
        hits = evidence.compact(rows, 4, 80)
        self.assertEqual(hits, [rows[0], ("r", "a.py", 4, 4, "u")])
        self.assertLessEqual(len(rm.format_hits(hits).encode()), 80)

    def test_rank_ties_match_python(self):
        vector = struct.pack("<f", 1)
        rows = [(i, vector) for i in range(99, -1, -1)]
        self.assertEqual(rm.nearest(rows, vector), list(range(64)))
        with patch.object(rm, "engine_available", return_value=False):
            self.assertEqual(rm.nearest(rows, vector), list(range(64)))

    def test_module_and_route_connections(self):
        if not rm.engine_available():
            self.skipTest("requires the Go AST helper")
        self.track("orders", "go.mod", "module example.local/orders\n")
        self.track("mail", "import.go", 'package mail\nimport "example.local/orders/model"\n')
        self.track("orders", "route.go", 'package api\nfunc Serve(){ http.HandleFunc("/orders", handler) }')
        self.track("mail", "client.go", 'package mail\nfunc Fetch(){ http.Get("/orders") }')
        self.sync()
        graph = "\n".join(evidence.graph(self.db, "example.local/orders", None, 5))
        self.assertIn("module  example.local/orders", graph)
        self.assertIn("requires  example.local/orders", graph)
        summary = "\n".join(evidence.overview(self.db, "mail"))
        self.assertIn("Candidate requires example.local/orders", summary)
        self.assertIn("Candidate requests /orders", summary)
        self.assertNotIn("orders/go.mod", "\n".join(evidence.overview(self.db, "mail", cross_repo=False)))

    def test_exact_contract_investigation_links_seed_hits(self):
        self.sync()
        trail = []
        rm.retrieve(self.db, "order.ready", True, trail=trail)
        self.assertTrue(any("order.ready" in step and "consumes" in step for step in trail))

    def test_chat_scoping_followup_and_stale_evidence(self):
        self.sync()
        request = dict(repo="orders", style="auto", question="Who calls it?",
                       history=[dict(question="Explain CreateOrder", summary="Notify")])
        with patch.object(rm.llm, "api", side_effect=AssertionError("no inference")):
            result = rm.query_chat(self.state, self.repos, True, request)
            self.assertEqual({h[0] for h in result["hits"]}, {"orders"})
            self.assertFalse(result["blocks"])
            self.first.write_text("package api\n")
            with self.assertRaises(rm.OperationError):
                rm.query_chat(self.state, self.repos, True, request)

    def test_chat_hybrid_flow_and_overview(self):
        self.track("orders", "README.md", "Start by creating an order.")
        self.track("orders", "main.go", "package main\nfunc main(){}")
        self.track("orders", "fake_test.go", "package api\nfunc TestOrder(){CreateOrder()}")
        vector = struct.pack("<ff", 0, 1)
        with closing(rm.open_db(self.state, False)) as db, patch.object(rm.llm, "check", return_value="v1"), \
                patch.object(rm.llm, "embed", side_effect=lambda batch, **kwargs: [vector]*len(batch)), \
                patch.object(rm.llm, "chat", return_value='{"blocks":[{"section":"Answer",'
                    '"text":"CreateOrder publishes an event.","sources":[1]}]}') as chat:
            rm.sync(db, self.repos, self.state, False)
            request = dict(repo=None, style="auto", question="Explain CreateOrder", history=[])
            result = rm.query_chat(self.state, self.repos, False, request)
            self.assertEqual(result["blocks"][0]["sources"], [1])
            self.assertEqual([h[0] for h in result["hits"][:2]], ["orders", "fulfillment"])
            self.assertIn("Ship", result["hits"][1][-1])
            chat.side_effect = rm.OperationError("Unavailable")
            result = rm.query_chat(self.state, self.repos, False,
                                   request | dict(repo="orders", question="Architecture overview"))
            self.assertEqual(result["warning"], "Unavailable")
            self.assertEqual({h[0] for h in result["hits"]}, {"orders"})
            self.assertEqual({h[1] for h in result["hits"][:3]}, {"README.md", "main.go", "api/create.go"})

    def test_repeated_implementations_leave_room_for_caller(self):
        for i in range(5):
            self.track("orders", f"adapters/item{i}.py", "def Convert(value): return value")
        self.track("orders", "entry.py", "def Start(value): return Convert(value)")
        self.track("orders", "test_convert.py", "def test_example(): assert Convert(2) == 2")
        self.sync()
        regular = rm.retrieve(self.db, "Convert", True, top=4)
        self.assertIn("entry.py", {h[1] for h in regular})
        self.assertNotIn("test_convert.py", {h[1] for h in regular})
        comparison = rm.retrieve(self.db, "Compare Convert implementations", True, top=5)
        self.assertEqual(sum(h[1].startswith("adapters/") for h in comparison), 5)

    def test_three_named_repos_and_followup_exclude_unrelated_listener(self):
        extra = self.base / "unrelated"
        rm.git(self.base, "init", "-q", "--template=", str(extra))
        self.repos["unrelated"] = str(extra)
        self.track("unrelated", "entry.go", 'package main\nfunc Other(){ bus.Listen("order.ready", run) }')
        for i in range(7):
            self.track("orders", f"notes{i}.md", "orders flow " * 200)
        vector = struct.pack("<ff", 0, 1)
        with closing(rm.open_db(self.state, False)) as db, patch.object(rm.llm, "check", return_value="v1"), \
                patch.object(rm.llm, "embed", side_effect=lambda batch, **kwargs: [vector]*len(batch)), \
                patch.object(rm.llm, "chat", return_value='{"bad":"private output"}') as chat:
            rm.sync(db, self.repos, self.state, False)
            question = "Investigate how orders, fulfillment and mail interact. Trace order.ready."
            request = dict(repo=None, style="architecture", question=question, history=[])
            first = rm.query_chat(self.state, self.repos, False, request)
            second = rm.query_chat(self.state, self.repos, False, request | dict(
                question="Explain it more clearly", history=[dict(question=question, summary="")]))
            self.assertEqual(chat.call_count, 4)
            for result in (first, second):
                self.assertEqual({hit[0] for hit in result["hits"]}, {"orders", "fulfillment", "mail"})
                self.assertEqual(len({hit[0] for hit in result["hits"][:3]}), 3)
                self.assertIn("missing paragraphs", result["warning"])
                self.assertNotIn("private output", str(result))
                self.assertFalse(result["blocks"])
                terms = set()
                for note in result["outline"]:
                    for term in ("order.ready", "mail.ready"):
                        if term in note["text"]:
                            terms.add(term)
                            self.assertEqual(len(note["sources"]), 2)
                            for index in note["sources"]:
                                self.assertIn(term, result["hits"][index - 1][4])
                self.assertEqual(terms, {"order.ready", "mail.ready"})
            for call in chat.call_args_list:
                self.assertNotIn("unrelated/", str(call))

    def test_follow_go_payload_and_long_implementation(self):
        if not rm.engine_available():
            self.skipTest("requires the Go AST helper")
        self.track("orders", "payload.go", "package api\ntype ReceiptPayload struct { OrderID string }\n")
        self.track("mail", "payload.go", "package api\ntype ReceiptPayload struct { WrongField int }\n")
        self.track("orders", "other_test.go", "package api\ntype ReceiptPayload struct { Test int }\n")
        self.track("orders", "handle.go", "package api\nfunc HandleReceipt(p ReceiptPayload) error {\n"
                   + "    // Validate receipt\n"*70 + "    return sendReceipt(p)\n}\n")
        self.sync()
        stats = {}
        simple = rm.retrieve(self.db, "HandleReceipt", True, repo="orders")
        detailed = rm.retrieve(self.db, "HandleReceipt", True, repo="orders", quality="detailed", stats=stats)
        self.assertNotIn("payload.go", [h[1] for h in simple])
        self.assertIn("payload.go", [h[1] for h in detailed])
        self.assertTrue(any("sendReceipt(p)" in h[4] for h in detailed))
        self.assertFalse(any("WrongField" in h[4] or "Test int" in h[4] for h in detailed))
        self.assertEqual(stats["definitions"], 1)
        rm.check_sources(detailed, self.repos)

    def test_quick_symbol_skips_vectors_but_keeps_local_answer(self):
        vector = struct.pack("<ff", 0, 1)
        with closing(rm.open_db(self.state, False)) as db, patch.object(rm.llm, "check", return_value="v1"), \
                patch.object(rm.llm, "embed", side_effect=lambda batch, **kwargs: [vector]*len(batch)) as embed, \
                patch.object(rm.llm, "chat", return_value="CreateOrder publishes order.ready [1]") as chat:
            rm.sync(db, self.repos, self.state, False)
            embed.reset_mock()
            request = dict(repo="orders", style="auto", question="Explain CreateOrder", history=[], quality="quick")
            result = rm.query_chat(self.state, self.repos, False, request)
            embed.assert_not_called()
            chat.assert_called_once()
            self.assertEqual(result["stats"]["search"], "exact + graph")
            self.assertEqual(result["stats"]["passes"], 1)
            self.assertEqual(result["blocks"][0]["sources"], [1])
            result = rm.query_chat(self.state, self.repos, False, request | dict(question="Explain events"))
            embed.assert_called_once()
            self.assertEqual(result["stats"]["search"], "hybrid")

    def test_single_service_teaching_diagram_scope_reset_and_early_preview(self):
        self.track("orders", "README.md", "Process incoming orders")
        self.track("orders", "routes.go", 'package api\nfunc RegisterRoutes(){ r.HandleFunc("/buy", Buy) }')
        self.track("orders", "buy.go", 'package api\nfunc Buy(){\n if disabled { return }\n CreateOrder()\n}')
        self.track("mail", "buy.go", 'package mail\nfunc Buy(){ WrongService() }')
        vector = struct.pack("<ff", 0, 1)
        events = []

        def preview(result):
            if result["blocks"]:
                self.assertEqual(result["blocks"][0]["text"], "orders handles purchases.")
                events.append("partial")
                return
            self.assertFalse(result["blocks"])
            self.assertIn("diagram", result)
            self.assertNotIn("WrongService", str(result))
            events.append("map")

        def generate(messages, **kwargs):
            self.assertNotIn("WrongService", str(messages))
            self.assertNotIn("previous-topic", str(messages))
            events.append("chat")
            return '{"Architecture":[{"sources":[1],"text":"orders handles purchases."}]}'

        with closing(rm.open_db(self.state, False)) as db, patch.object(rm.llm, "check", return_value="v1"), \
                patch.object(rm.llm, "embed", side_effect=lambda batch, **kwargs: [vector]*len(batch)) as embed, \
                patch.object(rm.llm, "chat", side_effect=generate):
            rm.sync(db, self.repos, self.state, False)
            embed.reset_mock()
            question = "Please tell me end to end flow orders service theory with high level low diagram"
            old = dict(question="Explain fulfillment and mail previous-topic", summary="WrongService")
            request = dict(repo=None, style="learn", question=question, history=[old])
            result = rm.query_chat(self.state, self.repos, False, request, preview=preview)
            self.assertEqual(events, ["map", "chat", "partial", "chat"])
            self.assertEqual(result["scope"], ["orders"])
            self.assertEqual({hit[0] for hit in result["hits"]}, {"orders"})
            self.assertEqual(embed.call_args.args[0], [question])
            self.assertIn("Buy", [name for row in result["hits"] for name in row[4].split("(")[0].split()])
            self.assertTrue(result["diagram"]["system"])
            if rm.engine_available():
                links = result["diagram"]["path"]
                self.assertEqual([link["right"] for link in links], ["Buy", "CreateOrder"])
                self.assertEqual(links[0]["label"], "argument")
                self.assertTrue(all(link["possible"] for link in links))
                self.assertTrue(any(e["line"] == 3 and e["label"] == "condition" for e in result["diagram"]["code"]))
            self.first.write_text("package api")
            with self.assertRaisesRegex(rm.OperationError, "Evidence changed"):
                rm.query_chat(self.state, self.repos, False, request, preview=preview)
            self.assertEqual(events.count("map"), 1)

    def test_lexical_diagram_supports_matching_peers_without_chat(self):
        self.sync()
        with patch.object(rm.llm, "api", side_effect=AssertionError("no inference")):
            result = rm.query_chat(self.state, self.repos, True, dict(
                repo=None, style="auto", question="Draw orders and fulfillment diagram", history=[]))
        self.assertNotIn("mail", [h[0] for h in result["hits"]])
        match = next(e for e in result["diagram"]["system"] if e["label"] == "order.ready")
        self.assertEqual((match["left"], match["right"]), ("orders", "fulfillment"))
        self.assertTrue(match["possible"])
        self.assertEqual(len(match["sources"]), 2)
        for i in match["sources"]:
            self.assertIn("order.ready", result["hits"][i-1][-1])
        sender = match["sources"][0]
        guide = rm.flow.reading_guide(result["diagram"], result["hits"],
                                      [{"section": "Execution flow", "sources": [sender]}])
        self.assertTrue(any("callback" in note["text"] for note in guide))
        self.assertTrue(all(sender not in note["sources"] for note in guide))

    def test_diagram_ignores_test_files_and_hidden_source(self):
        hits = [("orders", "entry.go", 3, 3, 'run()'), ("orders", "test_a.py", 1, 1, 'publish("hidden")')]
        parts = [dict(Start=2, End=5, Name="Hidden", Facts=[
            dict(Line=3, Kind="invoke", Term="run"), dict(Line=4, Kind="produces", Term="hidden")])]
        diagram = rm.flow.build(hits, {("orders", "entry.go"): parts})
        self.assertNotIn("hidden", str(diagram).lower())
        self.assertEqual(diagram["code"][0]["left"], "entry.go")
        self.assertEqual(diagram["code"][0]["line"], 3)

    def test_follow_registration_argument_missing_from_ranked_candidates(self):
        self.track("orders", "routes.go", 'package api\nfunc Routes(){ r.HandleFunc("/buy", h.ProcessOrder) }')
        self.track("orders", "process.go", 'package api\nfunc ProcessOrder(){ ValidateOrder() }')
        self.track("orders", "validate.go", 'package api\nfunc ValidateOrder(){}')
        self.track("mail", "process.go", 'package mail\nfunc ProcessOrder(){ WrongService() }')
        self.sync()
        seed = self.db.execute("SELECT repo,path,a,b,body FROM chunks WHERE symbol='Routes'").fetchone()
        stats = {}
        rows = list(evidence.investigate_rows(self.db, iter([seed]), ["orders"], stats, architecture=True))
        self.assertEqual([row[1] for row in rows], ["routes.go", "process.go", "validate.go"])
        self.assertEqual(stats["followed"], 2)
        self.track("orders", "another.go", "package api\nfunc ProcessOrder(){}")
        self.sync()
        self.assertEqual(list(evidence.follow_handlers(self.db, [seed], {seed[:3]}, {})), [])

    def test_compare_queries_once_checks_each_tag_and_reuses_evidence(self):
        from contextlib import redirect_stderr
        from types import SimpleNamespace

        vector = struct.pack("<ff", 0, 1)
        args = SimpleNamespace(cmd="ask", style="learn", question="Explain CreateOrder", repo="orders",
                               top=10, hops=1, quality="quick", compare=True, lexical=False, stats=False)
        with closing(rm.open_db(self.state, False)) as db, patch.object(rm.llm, "check", return_value="v1"), \
                patch.object(rm.llm, "embed", side_effect=lambda batch, **kwargs: [vector]*len(batch)), \
                patch.object(rm.llm, "chat", return_value="CreateOrder publishes order.ready [1]") as chat, \
                patch.object(rm, "retrieve", wraps=rm.retrieve) as search, redirect_stderr(StringIO()) as errors:
            rm.sync(db, self.repos, self.state, False)
            rm.run_search(db, args, self.repos)
            search.assert_called_once()
            first, second = chat.call_args_list
            self.assertEqual((first.kwargs["model"], second.kwargs["model"]), rm.llm.CHAT_MODELS)
            self.assertEqual(first.args, second.args)
            for tag in rm.llm.CHAT_MODELS:
                self.assertIn(tag, errors.getvalue())

    def test_unavailable_26b_yields_actual_12b_lesson_without_source_map(self):
        import json
        self.track("orders", "README.md", "Orders accepts customer orders for the warehouse.")
        tags = [{"name": t, "digest": "v1"} for t in (rm.llm.EMBED, rm.llm.CHAT)]
        chats, previews = [], []

        def api(route, payload=None):
            if route == "tags":
                return {"models": tags}
            if route == "embed":
                self.assertEqual(payload["model"], rm.llm.EMBED)
                return {"embeddings": [[0, 1] for _ in payload["input"]]}
            self.assertEqual(payload["model"], rm.llm.CHAT)
            chats.append(payload)
            self.assertIn("theory only", payload["messages"][0]["content"])
            self.assertNotIn("Implementation map", payload["messages"][1]["content"])
            lesson = {s: [dict(sources=[1], text="Orders " + s)] for s in rm.answers.THEORY}
            lesson["Concepts"][0]["text"] = ("Orders separates the act of accepting an order from sending a message. "
                "A publisher announces that work is available. A subscriber can then decide when to process it. "
                "Publishing alone cannot demonstrate that the later work ran.")
            return {"done": True, "model": rm.llm.CHAT, "message": {"content": json.dumps(lesson)}}

        with patch.object(rm.llm, "api", side_effect=api), patch.dict(os.environ, REPOMIND_CHAT_MODEL="gemma4:26b"):
            with closing(rm.open_db(self.state, False)) as db:
                rm.sync(db, self.repos, self.state, False)
            request = dict(repo=None, style="deep", quality="detailed", diagrams="on", history=[],
                           question="Teach me orders from scratch. Show a diagram. Please give only theory dont give diagram")
            with patch.object(rm.flow, "build", side_effect=AssertionError("diagram requested")):
                answer = rm.query_chat(self.state, self.repos, False, request, preview=lambda r: previews.append(dict(r)))
            self.assertEqual(answer["model"], "gemma4:12b")
            self.assertEqual(answer["stats"]["model"], "gemma4:12b")
            self.assertEqual(len(chats), 1)
            self.assertEqual([b["section"] for b in answer["blocks"]], list(rm.answers.THEORY))
            self.assertEqual(answer["scope"], ["orders"])
            self.assertNotIn("warning", answer)
            self.assertTrue(all("diagram" not in r for r in [answer, *previews]))
            tags.pop()
            with patch.object(rm, "retrieve", side_effect=AssertionError("unexpected search")), \
                    self.assertRaisesRegex(rm.OperationError, "No usable local chat model"):
                rm.query_chat(self.state, self.repos, False, request)

    def test_service_walkthrough_prefers_business_request_over_probes_and_logging(self):
        self.track("orders", "README.md", "Accept orders and publish to a waiting warehouse.")
        self.track("orders", "main.go", "package main\nfunc main(){ NewServer() }")
        self.track("orders", "api/server.go", """package api
func NewServer(){ log.Info("start"); setupRoutes() }
func setupRoutes(){
    r.GET("/health", h.CheckServer)
    r.GET("/ready", Ready)
    r.GET("/metrics", Metrics)
    r.GET("/orders", ListOrders)
    r.GET("/prices", Prices)
    r.GET("/catalog", Catalog)
    r.GET("/products", Products)
    r.GET("/regions", Regions)
    r.POST("/orders", auth, h.SubmitOrder) // submit after authorization
    r.GET("/orders/:id", ViewOrder)
    r.GET("/orders/:id/details", Details)
}
""")
        self.track("orders", "api/submit.go", "package api\nfunc SubmitOrder(){ CreateOrder() }")
        self.track("orders", "logger/logger.go", "package logger\nfunc Info(){ bound() }\nfunc bound(){ encode() }")
        self.track("orders", "AGENTS.md", "Orders service flow")
        self.sync()
        question = "Teach me orders from scratch. Draw a diagram and follow one realistic request."
        hits = rm.retrieve(self.db, question, True, overview=["orders"], architecture=True, quality="detailed")
        self.assertFalse({"logger/logger.go", "AGENTS.md"} & {h[1] for h in hits})
        self.assertIn("api/submit.go", {h[1] for h in hits})
        self.assertIn("SubmitOrder", evidence.request_hint(hits, question))
        diagram = rm.check_sources(hits, self.repos, diagram=True, question=question)
        self.assertNotIn("/health", str(diagram["system"]))
        self.assertNotIn("/metrics", str(diagram["system"]))
        self.assertLessEqual(sum(e["label"] == "route" for e in diagram["system"]), 2)
        if rm.engine_available():
            self.assertEqual(diagram["path"][0]["left"], "POST /orders")
            self.assertEqual([e["right"] for e in diagram["path"]], ["SubmitOrder", "CreateOrder"])
            self.assertNotIn("CheckServer", str(diagram["code"]))
            self.assertTrue(any(e["left"] == "POST /orders" and e["right"] == "h.SubmitOrder"
                                for e in diagram["code"]))
            self.assertTrue(any(e["right"] == "order.ready" for e in diagram["system"]))
            self.assertIn("/health", str(rm.check_sources(hits, self.repos, diagram=True, question="health probes")))
        direct = rm.retrieve(self.db, "logger Info", True, overview=["orders"], architecture=True)
        self.assertIn("logger/logger.go", {h[1] for h in direct})
