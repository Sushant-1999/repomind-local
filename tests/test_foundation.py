"""Offline boundary tests. Each checkout and registry is disposable."""
from contextlib import closing, redirect_stderr, redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import repomind as rm
import safety


class FoundationTest(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(tempfile.TemporaryDirectory())
        self.base = Path(temp).resolve()
        self.state = self.base / "state"
        self.cfg = self.state / "repos.json"
        self.repo = self.base / "demo checkout"
        self.enterContext(patch.dict(os.environ, REPOMIND_HOME=str(self.state)))
        self.enterContext(patch.object(rm.llm, "api", side_effect=AssertionError("model call")))
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("network")))
        self.addCleanup(os.umask, os.umask(0o077))
        rm.git(self.base, "init", "-q", "--template=", str(self.repo))

    def run_cli(self, *args, code=0):
        out, err = StringIO(), StringIO()
        with patch.object(sys, "argv", ["rmind", *map(str, args)]), redirect_stdout(out), redirect_stderr(err):
            try:
                result = rm.cli()
            except SystemExit as exc:
                result = exc.code
        self.assertEqual(result, code, err.getvalue())
        self.assertNotIn("Traceback", err.getvalue())
        if code:
            self.assertIn("RepoMind:", err.getvalue())
        return out.getvalue() + err.getvalue()

    def register(self):
        self.run_cli("add-repo", "demo", self.repo)

    def track(self, root, rel, text):
        path = root / rel
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_text(text)
        rm.git(root, "add", "--", rel)
        return path

    def test_invalid_roots_leave_no_state(self):
        child = self.repo / "sub"
        child.mkdir()
        file = self.repo / "file"
        file.touch()
        link = self.base / "link"
        link.symlink_to(self.repo)
        for path in ("", self.base / "missing", file, child, link, self.base,
                     child / "..", safety.BASE, "bad\nname"):
            with self.subTest(path=path):
                self.run_cli("add-repo", "demo", path, code=2)
                self.assertFalse(self.state.exists())

    def test_state_rejected_before_directory_creation(self):
        link = self.base / "link"
        link.symlink_to(self.base)
        for path in ("", "relative", self.repo / "new", self.repo / "a/b",
                     link / "unsafe", safety.BASE / "runtime", self.base / "x/../unsafe"):
            with self.subTest(path=path), patch.dict(os.environ, REPOMIND_HOME=str(path)):
                self.run_cli("add-repo", "demo", self.repo, code=2)
        self.assertFalse((self.repo / "new").exists())
        self.assertFalse((self.repo / "a").exists())
        self.assertFalse((self.base / "unsafe").exists())

    def test_private_state_and_sqlite_sidecars(self):
        self.register()
        self.assertEqual(stat.S_IMODE(self.state.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(self.cfg.stat().st_mode), 0o600)
        for lexical, filename in ((True, "lexical.db"), (False, "hybrid.db")):
            with closing(rm.open_db(self.state, lexical)):
                for suffix in ("", "-wal", "-shm"):
                    path = self.state / (filename + suffix)
                    self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            (self.state / filename).chmod(0o644)
            with self.assertRaises(rm.InputError):
                rm.open_db(self.state, lexical)

    def test_refuse_insecure_modes_and_links(self):
        self.register()
        self.state.chmod(0o755)
        self.assertIn("0700", self.run_cli("--lexical", "status", code=2))
        self.state.chmod(0o700)
        self.cfg.chmod(0o640)
        self.assertIn("0600", self.run_cli("--lexical", "status", code=2))
        target = self.base / "target"
        target.write_text("private-marker")
        self.cfg.unlink()
        self.cfg.symlink_to(target)
        self.run_cli("add-repo", "demo", self.repo, code=2)
        self.cfg.unlink()
        self.register()
        for suffix in ("", "-shm", "-wal", "-journal"):
            entry = self.state / ("lexical.db" + suffix)
            for link in (entry.symlink_to, entry.hardlink_to):
                link(target)
                self.run_cli("--lexical", "sync", code=2)
                entry.unlink()
        self.assertEqual(target.read_text(), "private-marker")

    def test_registry_validation_and_no_secret_echo(self):
        self.state.mkdir()
        for data in (b"{private-marker", b"\xff", b"[]", b"null", b'{"a": 1}', b'{"a": ""}',
                     b'{"bad name": "/private-marker"}', b'{"a": "relative"}',
                     b'{"a":"/foo","a":"/bar"}', b'{"a":"/foo","b":"/foo"}',
                     b'{"a":"/foo/../bar"}', b'{"a":"/bad\\u0000name"}',
                     b" " * (safety.MAX_CONFIG + 1), json.dumps({"a": str(self.state)}).encode()):
            with self.subTest(sample=data[:40]):
                self.cfg.write_bytes(data)
                result = self.run_cli("--lexical", "status", code=2)
                self.assertNotIn("private-marker", result)
                self.assertFalse((self.state / "lexical.db").exists())

    def test_atomic_registration_and_alias_conflicts(self):
        trap = self.state / "repos.tmp"
        self.state.mkdir()
        target = self.base / "untouched"
        trap.symlink_to(target)
        self.register()
        self.register()
        self.assertFalse(target.exists())
        self.run_cli("add-repo", "bad/alias", self.repo, code=2)
        self.run_cli("add-repo", "other", self.repo, code=2)
        other = self.base / "other"
        rm.git(self.base, "init", "-q", "--template=", str(other))
        self.run_cli("add-repo", "demo", other, code=2)
        with patch.object(os, "replace", side_effect=OSError("private-marker")):
            output = self.run_cli("add-repo", "other", other, code=1)
        self.assertNotIn("private-marker", output)
        self.assertEqual(json.loads(self.cfg.read_text()), {"demo": str(self.repo)})
        self.assertEqual(set(self.state.iterdir()), {self.cfg, trap})

    def test_tracked_links_and_traversal(self):
        self.register()
        source = self.track(self.repo, "src/main.py", "examplemarker")
        file = self.track(self.repo, "file.py", "examplemarker")
        self.run_cli("--lexical", "sync")
        outside = self.base / "outside"
        source.parent.rename(outside)
        source.parent.symlink_to(outside)
        file.unlink()
        file.symlink_to(outside / "main.py")
        for name in ("src/main.py", "file.py", "../outside/main.py", str(outside / "main.py"),
                     "./file.py", "src//main.py"):
            self.assertIsNone(rm.source(self.repo, name))
        self.assertIn("2 removed", self.run_cli("--lexical", "sync"))
        self.run_cli("--lexical", "context", "examplemarker", code=2)

    def test_exclusions_independent_of_extension(self):
        for name in ("keys/id_rsa.py", "config.env.sh", "api_key.go", "PASSWORD.md",
                     "credentials/app.py", "private-key.ts", "cert.pem.md", "node_modules/code.js"):
            with self.subTest(name=name):
                path = self.repo / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("harmless")
                self.assertIsNone(rm.source(self.repo, name))
        file = self.repo / "main.py"
        for content in ('"api_key": "dummyvalue"', "export PASSWORD=somefixture",
                        "-----BEGIN OPENSSH PRIVATE KEY-----", "Bearer " + "x"*20,
                        "ghp_" + "x"*24, "postgres://example:dummy@localhost",
                        "x"*3001, "binary\0data", "a\n"*125001):
            file.write_text(content)
            self.assertIsNone(rm.source(self.repo, file.name))
        file.write_text("def main(): pass")
        self.assertIsNotNone(rm.source(self.repo, file.name))

    def test_revalidate_before_model_access(self):
        self.register()
        self.repo.rename(self.base / "moved")
        self.assertIn("demo", self.run_cli("sync", code=2))

    def test_malformed_literal(self):
        self.assertIsNone(rm.KEY.fullmatch("a/" * 60 + "!"))
        for term in ("orders.created", "app/v1/{id}", "tenant:queue", "order-ready"):
            self.assertIsNotNone(rm.KEY.fullmatch(term))

    def test_unsafe_engine_link(self):
        linked = self.base / "helper"
        linked.symlink_to(self.base / "missing")
        with patch.object(safety, "ENGINE", linked):
            self.run_cli("--lexical", "doctor", code=2)

    def test_offline_cli_and_git_isolation(self):
        self.track(self.repo, "demo.py", "def bake(): pass")
        with patch.dict(os.environ, GIT_DIR="missing", GIT_INDEX_FILE="missing",
                        GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="core.worktree",
                        GIT_CONFIG_VALUE_0="missing"):
            self.register()
            self.run_cli("--lexical", "doctor")
            self.run_cli("--lexical", "sync")
            for args in (("context", "bake"), ("bench", "bake"), ("status",), ("map",)):
                self.assertIn("demo", self.run_cli("--lexical", *args))
            self.run_cli("--lexical", "ask", "bake", code=2)
            self.assertFalse((self.state / "hybrid.db").exists())

    def test_interrupt_rolls_back_both_repositories(self):
        self.register()
        other = self.base / "other"
        rm.git(self.base, "init", "-q", "--template=", str(other))
        self.run_cli("add-repo", "other", other)
        first = self.track(self.repo, "start.py", 'start("jobs.ready")')
        self.track(other, "finish.py", 'finish("jobs.ready")')
        self.run_cli("--lexical", "sync")
        first.write_text("replacement()")
        with patch.object(rm, "source", side_effect=[rm.source(self.repo, "start.py"), KeyboardInterrupt()]):
            self.run_cli("--lexical", "sync", code=130)
        result = self.run_cli("--lexical", "context", "start")
        self.assertIn("demo/start.py:1", result)
        self.assertIn("other/finish.py:1", result)
        self.assertNotIn("replacement", result)

    def test_git_failures_and_invalid_arguments_are_redacted(self):
        for error in (subprocess.TimeoutExpired("private-marker", 60),
                      subprocess.CalledProcessError(1, "private-marker", stderr=b"private-marker")):
            with patch.object(subprocess, "run", side_effect=error):
                self.assertNotIn("private-marker", self.run_cli("add-repo", "demo", self.repo, code=1))
        self.assertNotIn("private-marker", self.run_cli("context", "--private-marker", code=2))

    def test_interpreter_discovery_and_explicit_override(self):
        env = os.environ.copy()
        env.pop("PYTHON", None)
        env["PATH"] = str(self.base) + ":/usr/bin:/bin"
        (self.base / "python3").symlink_to("/usr/bin/false")
        (self.base / "python3.15").symlink_to(sys.executable)
        cmd = [safety.BASE / "rmind", "--lexical", "doctor"]
        result = subprocess.run(cmd, capture_output=True, env=env)
        self.assertEqual(result.returncode, 0, result.stderr)
        env["PYTHON"] = str(self.base / "missing")
        result = subprocess.run(cmd, capture_output=True, env=env)
        self.assertEqual(result.returncode, 2)
        self.assertIn(b"Python 3.12+", result.stderr)

    def test_registry_change_blocks_stale_index(self):
        self.track(self.repo, "demo.py", "def bake(): pass")
        self.register()
        self.run_cli("--lexical", "sync")
        other = self.base / "other"
        rm.git(self.base, "init", "-q", "--template=", str(other))
        self.run_cli("add-repo", "other", other)
        for args in (("context", "bake"), ("graph", "bake"), ("overview",), ("map",)):
            self.assertIn("sync", self.run_cli("--lexical", *args, code=2))
        self.run_cli("--lexical", "sync")
        self.assertIn("demo.py", self.run_cli("--lexical", "context", "bake"))

    def test_repeat_sync_and_benchmark(self):
        self.track(self.repo, "demo.py", "def bake(): pass")
        self.register()
        self.run_cli("--lexical", "sync", "--runs", 3, code=2)
        self.run_cli("--lexical", "sync", "--runs", 3, "--interval", 1, code=2)
        with patch.object(rm.time, "sleep") as sleep:
            result = self.run_cli("--lexical", "sync", "--runs", 2, "--interval", 30)
            sleep.assert_called_once_with(30)
        self.assertEqual(result.count("Sync committed."), 2)
        self.assertIn("3 retrievals", self.run_cli("--lexical", "bench", "bake", "--repeat", 3))

    def test_mock_hybrid_ask_and_stale_source(self):
        file = self.track(self.repo, "demo.py", "def bake(): pass")
        self.register()
        def response(route, payload=None):
            if route == "tags":
                return {"models": [{"name": name, "digest": "v1"} for name in (rm.llm.EMBED, *rm.llm.CHAT_MODELS)]}
            if route == "embed":
                return {"embeddings": [[1, 0] for _ in payload["input"]]}
            return {"done": True, "message": {"content": "Defines `bake` [1]"}}
        with patch.object(rm.llm, "api", side_effect=response) as model:
            self.run_cli("sync")
            self.assertIn("Defines `bake` [1]", self.run_cli("ask", "bake"))
            self.assertEqual(model.call_args_list[-3].args[1]["keep_alive"], 0)
            self.assertEqual(model.call_args.args[0], "chat")
            self.assertIn("demo/demo.py:1", model.call_args.args[1]["messages"][-1]["content"])
            file.write_text("def changed(): pass")
            model.reset_mock()
            self.assertIn("changed", self.run_cli("ask", "bake", code=1))
            self.assertNotIn("chat", [call.args[0] for call in model.call_args_list])

    def test_model_doctor_stops_at_chat_and_does_not_read_registry(self):
        def response(route, payload=None):
            if route == "tags":
                return {"models": [{"name": name, "digest": "test"} for name in (rm.llm.EMBED, *rm.llm.CHAT_MODELS)]}
            if route == "embed":
                return {"embeddings": [[1.0] * 768]}
            return {"done": True, "message": {"thinking": "private-marker", "content": ""}}
        with patch.object(rm.llm, "api", side_effect=response), patch.object(rm, "read_registry") as read:
            result = self.run_cli("doctor", code=1)
            read.assert_not_called()
        self.assertIn("Embedding dimensions: 768", result)
        self.assertIn("without a final answer", result)
        self.assertNotIn("private-marker", result)
        self.assertFalse(self.state.exists())
