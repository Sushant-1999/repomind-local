#!/usr/bin/env python3
"""Read tracked files locally. Store all state outside the tool checkout."""
import argparse
from collections import Counter
from contextlib import contextmanager, closing
from hashlib import sha256
import heapq
import http.client
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import struct
import subprocess
import sys
import time

import localmodel as llm
from safety import (
    ENGINE, InputError, OperationError, check_alias, database_path, engine_available,
    expand_home, git, local_path, read_registry, read_source, state_path, validate,
    write_registry,
)

EXTS = {".go", ".py", ".ts", ".tsx", ".js", ".java", ".rs", ".proto", ".sql",
        ".md", ".mod", ".sh", ".c", ".h", ".cpp", ".rb", ".kt", ".cs"}
BLOCK = {"vendor", "node_modules", "testdata", "fixtures", "dist", "build", "generated"}
NAMES = re.compile(
    r"secret|credential|private.?key|password|passwd|token|api[_-]?key|\.pb\.go$|"
    r"(?:^|[._-])(?:env|pem|p12|pfx|keystore|id_rsa|id_ed25519|kubeconfig)(?:$|[._-])", re.I)
SENSITIVE = re.compile(
    r"BEGIN [A-Z ]*PRIVATE KEY|(?:AKIA|ASIA)[A-Z0-9]{16}|"
    r"(?:gh[pousr]_|github_pat_|sk-ant-|sk-proj-|glpat-|xox[baprs]-)[\w-]{12,}|"
    r"(?i:bearer)\s+[\w.~-]{12,}|://[^/\s:@]+:[^/\s@]+@|"
    r"""(?i:password|passwd|api[_-]?key|(?:access[_-]?|auth[_-]?)?token|client[_-]?secret)"""
    r"""['"]?\s*[:=]+\s*(?:['"`][^'"`\n]+['"`]|[\w./+-]{8,})""")
# Slashes and hyphens can belong to either side of a separator. Commit to
# the first viable split so a long malformed literal cannot blow up matching.
KEY = re.compile(r"(?>[\w/-]+?[./:-][\w/{}/-]+)(?:[.:][\w/{}/-]+)*", re.ASCII)
STOP = set("what which how when where does the and are this from with into for across explain trace happens".split())


def source(root, rel):
    path = Path(rel)
    if (path.is_absolute() or str(path) != rel or any(p.startswith(".") or p.lower() in BLOCK or NAMES.search(p)
        for p in path.parts) or not rel.isprintable() or
        (path.suffix.lower() not in EXTS and path.name not in {"Dockerfile", "Makefile"})):
        return
    raw = read_source(root, path, 250000)
    if raw is None or len(raw) > 250000 or b"\0" in raw:
        return
    try:
        body = raw.decode()
    except UnicodeError:
        return
    if SENSITIVE.search(body) or any(len(line) > 3000 for line in body.split("\n")):
        return
    return sha256(raw).hexdigest(), body


@contextmanager
def analyzer():
    if not engine_available():
        yield None
        return
    with subprocess.Popen([str(ENGINE)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL) as proc:
        def parse(src):
            proc.stdin.write(json.dumps(src).encode() + b"\n")
            proc.stdin.flush()
            return json.loads(proc.stdout.readline())
        try:
            yield parse
        except BaseException:
            proc.kill()
            raise
        else:
            proc.stdin.close()
            if proc.wait():
                raise OperationError("Go analyzer failed. Rerun ./setup.sh")


def chunks(body, parse=None):
    lines = body.split("\n")
    parts = (parse(body) if parse else None) or []
    start = 1
    for part in [*parts, {"Start":len(lines)+1, "End":len(lines)}]:
        a, b = part["Start"], part["End"]
        for lo, hi, info in [(start, a-1, {}), (max(start, a), b, part)]:
            i = lo-1
            while i < hi:
                j, size = i, 0
                while j < hi and j-i < 60 and size + len(lines[j]) <= 3200:
                    size += len(lines[j])+1
                    j += 1
                if j == i:
                    raise OperationError("Oversized source line")
                text = "\n".join(lines[i:j])
                if text.strip():
                    name = info.get("Name", "")
                    edges = {("defines", name)} if name else set()
                    edges.update(("calls", c) for c in info.get("Calls") or [] if c in text)
                    keys = set(info.get("Keys") or [])
                    keys.update(re.findall(r'["`]([^"`\n]{4,140})["`]', text))
                    edges.update(("literal", k) for k in keys if k in text and KEY.fullmatch(k))
                    yield i+1, j, text, name, sorted(edges)
                if j == hi:
                    break
                i = max(i+1, j-6)
        start = max(start, b+1)


def open_db(state, lexical):
    db = sqlite3.connect(database_path(state, lexical), timeout=10)
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA foreign_keys=ON")
    db.executescript("""
        CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
        CREATE TABLE IF NOT EXISTS files(repo TEXT,path TEXT,hash TEXT,PRIMARY KEY(repo,path));
        CREATE TABLE IF NOT EXISTS chunks(id INTEGER PRIMARY KEY,repo TEXT,path TEXT,
            a INTEGER,b INTEGER,body TEXT,symbol TEXT,vec BLOB,
            FOREIGN KEY(repo,path) REFERENCES files ON DELETE CASCADE);
        CREATE INDEX IF NOT EXISTS byfile ON chunks(repo,path);
        CREATE TABLE IF NOT EXISTS edges(id INTEGER REFERENCES chunks ON DELETE CASCADE,
            kind TEXT,term TEXT,PRIMARY KEY(id,kind,term));
        CREATE INDEX IF NOT EXISTS byterm ON edges(term,kind);
        CREATE VIRTUAL TABLE IF NOT EXISTS fts USING fts5(repo,path,symbol,body);
        CREATE TRIGGER IF NOT EXISTS droptext AFTER DELETE ON chunks
            BEGIN DELETE FROM fts WHERE rowid=old.id; END;
    """)
    return db


def guard(db, digest):
    old = db.execute("SELECT v FROM meta WHERE k='model'").fetchone()
    if old and old[0] != digest:
        raise OperationError("Embedding model changed. Use a fresh REPOMIND_HOME and reindex.")


def sync(db, repos, state, lexical):
    roots = {}
    for name, path in repos.items():
        check_alias(name)
        root = local_path(path, absolute=True)
        try:
            validate(root, state)
        except InputError as exc:
            raise InputError(f"Check the Git root for {name} in repos.json") from exc
        roots[name] = root
    digest = "lexical" if lexical else llm.check()
    with db, analyzer() as parse:
        version = "3-" + ("ast" if parse else "lines")
        db.execute("BEGIN IMMEDIATE")
        guard(db, digest)
        db.execute("INSERT OR REPLACE INTO meta VALUES ('model',?)", (digest,))
        for (alias,) in db.execute("SELECT DISTINCT repo FROM files").fetchall():
            if alias not in repos:
                db.execute("DELETE FROM files WHERE repo=?", (alias,))
        for name, root in roots.items():
            known = dict(db.execute("SELECT path,hash FROM files WHERE repo=?", (name,)))
            changed = skipped = unchanged = 0
            for raw in sorted(set(git(root, "ls-files", "-z").split(b"\0"))):
                if not raw:
                    continue
                rel = os.fsdecode(raw)
                item = source(root, rel)
                if not item:
                    skipped += 1
                    continue
                hashval, body = item
                hashval = version + hashval
                if known.pop(rel, None) == hashval:
                    unchanged += 1
                    continue
                db.execute("DELETE FROM files WHERE repo=? AND path=?", (name,rel))
                db.execute("INSERT INTO files VALUES (?,?,?)", (name, rel, hashval))
                parts = list(chunks(body, parse if rel.endswith(".go") else None))
                for off in range(0, len(parts), 16):
                    batch = parts[off:off+16]
                    vecs = [None]*len(batch) if lexical else llm.embed(
                        [f"{name}/{rel}\n{x[2]}" for x in batch])
                    for (a,b,text,sym,edges), vec in zip(batch,vecs,strict=True):
                        if vec:
                            db.execute("INSERT OR IGNORE INTO meta VALUES ('width',?)",(str(len(vec)),))
                            if int(db.execute("SELECT v FROM meta WHERE k='width'").fetchone()[0]) != len(vec):
                                raise OperationError("Embedding width changed")
                        row = db.execute("INSERT INTO chunks VALUES(NULL,?,?,?,?,?,?,?)",
                                         (name,rel,a,b,text,sym,vec)).lastrowid
                        db.execute("INSERT INTO fts(rowid,repo,path,symbol,body) VALUES(?,?,?,?,?)",
                                   (row,name,rel,sym,text))
                        db.executemany("INSERT INTO edges VALUES(?,?,?)",
                                       [(row,kind,value) for kind,value in edges])
                changed += 1
                if changed % 100 == 0:
                    print(name, changed, "changed files processed", flush=True)
            db.executemany("DELETE FROM files WHERE repo=? AND path=?", [(name,p) for p in known])
            print(f"{name}: {changed} changed, {unchanged} unchanged, {len(known)} removed, {skipped} skipped")
        if not lexical and llm.check() != digest:
            raise OperationError("Model changed during sync")
        db.execute("INSERT OR REPLACE INTO meta VALUES ('synced',?)", (str(time.time()),))
    print("Sync committed.")


def nearest(rows, query):
    def checked():
        for i, vec in rows:
            if len(vec) != len(query):
                raise OperationError("Embedding width mismatch")
            yield i, vec
    if engine_available():
        with subprocess.Popen([str(ENGINE), "rank"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL) as proc:
            proc.stdin.write(struct.pack("<I", len(query)//4) + query)
            for i, vec in checked():
                proc.stdin.write(struct.pack("<q", i) + vec)
            proc.stdin.close()
            result = proc.stdout.read()
            if proc.wait():
                raise OperationError("Vector scorer failed")
            return json.loads(result)
    q = memoryview(query).cast("f")
    scores = ((math.sumprod(q, memoryview(vec).cast("f")), i) for i,vec in checked())
    return [i for _,i in heapq.nlargest(64,scores)]


def retrieve(db, question, lexical, repo=None, top=10, hops=1):
    if not question.strip() or len(question.encode()) > 1600:
        raise InputError("Use a question between 1 and 1600 bytes")
    db.execute("BEGIN")
    try:
        params = (repo,) if repo else ()
        scope = " AND repo=?" if repo else ""
        words = dict.fromkeys(x for x in re.findall(r"[\w]{2,}",question.lower()) if x not in STOP)
        ranks = Counter()
        if words:
            expr = " OR ".join('"'+w+'"' for w in list(words)[:32])
            match = db.execute("SELECT rowid FROM fts WHERE fts MATCH ?" + scope +
                " ORDER BY bm25(fts,0.4,1.0,4.0,1.0) LIMIT 64", (expr,*params))
            for n,(i,) in enumerate(match):
                ranks[i] += 1.25/(60+n)
        if not lexical:
            guard(db, llm.check())
            q = llm.embed([question])[0]
            cursor = db.execute("SELECT id,vec FROM chunks WHERE 1"+scope, params)
            for n,i in enumerate(nearest(cursor, q)):
                ranks[i] += 1/(60+n)
        frontier = [i for i,_ in ranks.most_common(6)]
        visited = set()
        for depth in range(hops):
            extra = Counter()
            for i in frontier:
                if i in visited:
                    continue
                visited.add(i)
                matches = db.execute("""SELECT DISTINCT y.id FROM edges x JOIN edges y ON x.term=y.term
                    JOIN chunks c ON c.id=y.id WHERE x.id=? AND x.id!=y.id AND
                    ((x.kind='literal' AND y.kind='literal') OR
                     (x.kind='calls' AND y.kind='defines') OR (x.kind='defines' AND y.kind='calls'))
                    """ + scope + " ORDER BY y.id LIMIT 12", (i,*params))
                for (j,) in matches:
                    if j not in visited:
                        extra[j] += ranks[i]*0.7
            frontier = [i for i,_ in extra.most_common(8)]
            for i in frontier:
                ranks[i] += min(0.019,extra[i])
        hits, counts, remaining = [], Counter(), 14000
        for i,_ in ranks.most_common():
            r = db.execute("SELECT repo,path,a,b,body FROM chunks WHERE id=?", (i,)).fetchone()
            size = len(r[4].encode())+len(r[1].encode())+64
            if counts[r[:2]] >= 2 or size > remaining:
                continue
            hits.append(r)
            remaining -= size
            counts[r[:2]] += 1
            if len(hits) >= top:
                break
        return hits
    finally:
        db.rollback()


def format_hits(hits, full=True):
    return "\n\n".join(f"[{n}] {repo}/{path}:{a}-{b}"+("\n"+body if full else "")
                        for n,(repo,path,a,b,body) in enumerate(hits,1))


def clean(text):
    return "".join(c for c in text if c.isprintable() or c in "\n\t")


def grounded(answer, count):
    cites = {int(x) for x in re.findall(r"\[(\d+)\]",answer)}
    if not cites or min(cites)<1 or max(cites)>count:
        raise OperationError("Missing or invalid citation numbers. Inspect context instead.")
    return clean(answer)


class CLIParser(argparse.ArgumentParser):
    def error(self, message):
        # argparse may include the complete user question or an invalid path.
        self.print_usage(sys.stderr)
        self.exit(2, "RepoMind: Invalid arguments. Check the command and options with --help.\n")


def main():
    os.umask(0o077)
    p = CLIParser(description=__doc__)
    p.add_argument("--lexical", action="store_true", help="separate FTS-only index, no Ollama calls")
    sub = p.add_subparsers(dest="cmd",required=True)
    for cmd in ("sync","status","doctor","map"):
        sub.add_parser(cmd)
    add = sub.add_parser("add-repo")
    add.add_argument("alias")
    add.add_argument("path")
    for cmd in ("context","ask","bench"):
        search = sub.add_parser(cmd)
        search.add_argument("question")
        search.add_argument("--repo")
        search.add_argument("--top",type=int,choices=range(1,21),default=10)
        search.add_argument("--hops",type=int,choices=range(3),default=1)
    a = p.parse_args()
    if sys.version_info < (3,12) or sys.byteorder!="little":
        raise InputError("Python 3.12+ on little-endian hardware required")
    if a.cmd == "doctor":
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("CREATE VIRTUAL TABLE checkfts USING fts5(body)")
        print("SQLite FTS5 OK. Engine:", "Go" if engine_available() else "Python fallback")
        if not a.lexical:
            llm.check(chat=True)
            print("Embedding dimensions:",len(llm.embed(["test"])[0])//4)
            print(clean(llm.generate("What is the return value? [1] func Sum() int { return 2+3 }")))
        return
    state = state_path()
    repos = read_registry(state)
    if a.cmd == "add-repo":
        check_alias(a.alias)
        root = local_path(expand_home(a.path))
        validate(root, state)
        if a.alias in repos and repos[a.alias] != str(root):
            raise InputError("Alias in use. Choose another alias")
        if a.alias not in repos and str(root) in repos.values():
            raise InputError("Git root already registered under another alias")
        repos[a.alias] = str(root)
        write_registry(state, repos)
        print("Registered", a.alias)
        return
    if not repos:
        raise InputError("First register a Git root with add-repo NAME PATH")
    if getattr(a, "repo", None) is not None and a.repo not in repos:
        raise InputError("Unknown repository alias. Check status")
    if a.cmd == "ask" and a.lexical:
        raise InputError("Use context for offline search or sync the hybrid index for ask")
    with closing(open_db(state,a.lexical)) as db:
        if a.cmd=="sync":
            sync(db,repos,state,a.lexical)
        elif a.cmd in ("status","map"):
            stamp = db.execute("SELECT v FROM meta WHERE k='synced'").fetchone()
            print("Last sync:", time.ctime(float(stamp[0])) if stamp else "never")
            for name in repos:
                count = db.execute("SELECT count(*),count(DISTINCT path) FROM chunks WHERE repo=?",(name,)).fetchone()
                print(f"{name}: {count[1]} files, {count[0]} chunks")
                if a.cmd=="map":
                    for path, syms in db.execute("""SELECT path,group_concat(DISTINCT nullif(symbol,''))
                        FROM chunks WHERE repo=? GROUP BY path ORDER BY path""",(name,)):
                        print(" ",clean(path),clean((syms or "")[:180]))
        else:
            start = time.monotonic()
            hits = retrieve(db,a.question,a.lexical,a.repo,a.top,a.hops)
            if not hits:
                raise InputError("No hits. Check status, sync or broaden your question.")
            if a.cmd=="bench":
                print(f"{len(hits)} excerpts in {time.monotonic()-start:.3f}s (retrieval only)")
                print(clean(format_hits(hits,False)))
            elif a.cmd=="context":
                print(clean(format_hits(hits)))
            else:
                llm.check(chat=True)
                print(clean(format_hits(hits,False)),flush=True)
                print(grounded(llm.generate(a.question+"\n\n"+format_hits(hits)),len(hits)))


def cli():
    try:
        main()
        return 0
    except KeyboardInterrupt:
        print("RepoMind: Interrupted.", file=sys.stderr)
        return 130
    except (InputError, OperationError) as exc:
        print("RepoMind:", exc, file=sys.stderr)
        return 2 if isinstance(exc, InputError) else 1
    except sqlite3.Error:
        message = "SQLite failed. Check FTS5 support, state permissions, disk space and active writers"
    except (OSError, subprocess.SubprocessError):
        message = "Local I/O failed. Check paths, permissions, free space and ./setup.sh"
    except (http.client.HTTPException, ValueError, KeyError, TypeError, IndexError,
            AttributeError, OverflowError, RecursionError):
        message = "Invalid index, analyzer or model response. Check doctor and sync"
    print("RepoMind:", message, file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(cli())
