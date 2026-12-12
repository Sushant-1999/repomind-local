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
