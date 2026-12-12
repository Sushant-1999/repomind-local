from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import struct

import repomind as rm


def vectors(inputs):
    return [struct.pack("<ff",1,0) if "dispatch" in s.lower() else struct.pack("<ff",0,1) for s in inputs]


real_check, real_embed = rm.llm.check, rm.llm.embed


class LocalTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name).resolve()
        self.state = self.base / "state"
        self.state.mkdir()
        self.repos = {}
        for name in ("a","b"):
            path = self.base / name
            subprocess.run(["git","init","-q","--template=",str(path)],check=True)
            self.repos[name] = str(path)
        self.write("a","send.go",'package demo\nfunc Dispatch(){ Publish("bread.ready") }\n')
        self.write("b","event.go",'package demo\nfunc Listen(){ Subscribe("bread.ready") }\n')
        self.db = rm.open_db(self.state,False)
        self.addCleanup(self.db.close)
        self.check = self.enterContext(patch.object(rm.llm,"check",return_value="v1"))
        self.embed = self.enterContext(patch.object(rm.llm,"embed",side_effect=vectors))

    def write(self, alias, name, body):
        path = Path(self.repos[alias])/name
        path.parent.mkdir(parents=True,exist_ok=True)
        path.write_text(body)
        rm.git(path.parent,"-c","core.hooksPath=/dev/null","add","--",path.name)
        return path

    def sync(self, lexical=False):
        with redirect_stdout(StringIO()):
            rm.sync(self.db,self.repos,self.state,lexical)

    def test_incremental_and_deletion(self):
        self.sync()
        self.embed.reset_mock()
        self.sync()
        self.embed.assert_not_called()
        f = Path(self.repos["a"])/"send.go"
        f.write_text("package demo\nfunc NewTask(){}")
        self.sync()
        self.assertEqual(self.embed.call_count,1)
        self.assertFalse(rm.retrieve(self.db,"Dispatch",True))
        f.unlink()
        self.sync()
        self.assertFalse(rm.retrieve(self.db,"NewTask",True))
        self.assertFalse(self.db.execute("SELECT * FROM edges WHERE term='Dispatch'").fetchall())

    def test_transaction(self):
        self.sync()
        self.write("a","send.go","package demo\nfunc Replaced(){}")
        self.embed.side_effect = ValueError("bad embedding")
        with self.assertRaises(ValueError):
            self.sync()
        self.assertTrue(rm.retrieve(self.db,"Dispatch",True))
        self.assertFalse(rm.retrieve(self.db,"Replaced",True))

    def test_filters(self):
        for name in ("vendor/foo.go","secrets.go",".hidden/key.go","ignored.env","public.go"):
            self.write("a",name,'api_key = "demovalue"')
        root = Path(self.repos["a"])
        (root/"untracked.go").write_text("marker")
        (root/"link.go").symlink_to(root/"send.go")
        rm.git(root,"-c","core.hooksPath=/dev/null","add","link.go")
        self.sync()
        paths = self.db.execute("SELECT path FROM files WHERE repo='a'").fetchall()
        self.assertEqual(paths,[("send.go",)])

    def test_contract_and_scope(self):
        self.sync()
        self.assertEqual({r[0] for r in rm.retrieve(self.db,"Dispatch",True)},{"a","b"})
        for lexical in (True,False):
            self.assertEqual({r[0] for r in rm.retrieve(self.db,"Dispatch",lexical,"a")},{"a"})
        self.assertEqual(rm.retrieve(self.db,"Dispatch",False,top=1)[0][0],"a")

    def test_model_change(self):
        self.sync()
        self.check.return_value = "other"
        with self.assertRaises(ValueError):
            self.sync()
        with self.assertRaises(ValueError):
            rm.retrieve(self.db,"Dispatch",False)

    def test_lexical_is_offline(self):
        self.sync(True)
        self.assertTrue(rm.retrieve(self.db,"Dispatch",True))
        self.check.assert_not_called()
        self.embed.assert_not_called()

    def test_rank(self):
        rows = [(i,struct.pack("<ff",i/100,0)) for i in range(100)]
        self.assertEqual(rm.nearest(rows,struct.pack("<ff",1,0)), list(range(99,35,-1)))
        with self.assertRaises(ValueError):
            rm.nearest([(1,b"bad")],struct.pack("<ff",1,0))

    def test_citation_bounds(self):
        for s in ("made up","unavailable [0]","invalid [3]"):
            with self.assertRaises(ValueError):
                rm.grounded(s,2)
        self.assertEqual(rm.grounded("tested [2]",2),"tested [2]")

    def test_go_ranges(self):
        src = "package main\n\nfunc One() { Two() }\nfunc Two(){}"
        def fake(_):
            return [{"Name":"One","Start":3,"End":3,"Calls":["Two"]},
                    {"Name":"Two","Start":4,"End":4}]
        with rm.analyzer() as parse:
            parts = list(rm.chunks(src,parse or fake))
        self.assertEqual(parts[1][:2],(3,3))
        self.assertIn(("calls","Two"),parts[1][-1])
        self.assertIn(("defines","Two"),parts[2][-1])

    def test_invalid_vectors_and_remote(self):
        for v in ([], [[0,0]], [[float('nan')]]):
            with patch.object(rm.llm,"api",return_value={"embeddings":v}):
                with self.assertRaises(ValueError):
                    real_embed(["hi"])
        with patch.object(rm.llm,"api",return_value={"models":[
                {"name":rm.llm.EMBED,"digest":"d","remote_host":"example.invalid"}]}):
            with self.assertRaises(ValueError):
                real_check()

    def test_remove_repo(self):
        self.sync()
        del self.repos["b"]
        self.sync()
        self.assertEqual({r[0] for r in rm.retrieve(self.db,"Dispatch",True)},{"a"})
