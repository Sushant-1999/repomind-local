#!/usr/bin/env python3
"""Read tracked files locally. Store all state outside the tool checkout."""
import argparse
from collections import Counter
from contextlib import contextmanager, closing, nullcontext
from hashlib import sha256
import heapq
import http.client
from itertools import batched
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import statistics
import struct
import subprocess
import sys
import time

import answers
import evidence
import flow
import localmodel as llm
from safety import (
    ENGINE, InputError, OperationError, check_alias, database_path, engine_available,
    expand_home, git, local_path, read_registry, read_source, state_path, tracked_paths, validate,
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


def source(root, rel, previous=None):
    path = Path(rel)
    if (path.is_absolute() or str(path) != rel or any(p.startswith(".") or p.lower() in BLOCK or NAMES.search(p)
        for p in path.parts) or not rel.isprintable() or
        (path.suffix.lower() not in EXTS and path.name not in {"Dockerfile", "Makefile"})):
        return
    stamp = read_source(root, path, 250000, metadata=True)
    if not stamp:
        return
    if previous and previous[1] == stamp:
        return previous[0], None, stamp
    raw = read_source(root, path, 250000)
    if raw is None or len(raw) > 250000 or b"\0" in raw:
        return
    try:
        body = raw.decode()
    except UnicodeError:
        return
    if SENSITIVE.search(body) or any(len(line) > 3000 for line in body.split("\n")):
        return
    return sha256(raw).hexdigest(), body, stamp


@contextmanager
def analyzer(*, diagram=False):
    if not engine_available():
        yield None
        return
    with subprocess.Popen([str(ENGINE)] + (["diagram"] if diagram else []), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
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
                    edges = evidence.facts(text, info, i + 1, j)
                    if not name:
                        name = min((v for k, v in edges if k == "defines"), default="")
                    keys = set(info.get("Keys") or [])
                    keys.update(re.findall(r'["`]([^"`\n]{4,140})["`]', text))
                    edges.update(("literal", k) for k in keys if k in text and KEY.fullmatch(k))
                    yield i+1, j, text, name, sorted(edges)
                if j == hi:
                    break
                i = max(i+1, j-6)
        start = max(start, b+1)


SCHEMA = 1


def open_db(state, lexical):
    db = sqlite3.connect(database_path(state, lexical), timeout=10)
    try:
        version = db.execute("PRAGMA user_version").fetchone()[0]
        if version not in (0, SCHEMA):
            raise OperationError("Unsupported index version. Use a compatible RepoMind release")
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA foreign_keys=ON")
        if version == 0:
            migrate(db)
        return db
    except BaseException:
        db.close()
        raise


def migrate(db):
    # Both fresh and PR 01 databases start at version zero. SQLite rolls
    # back DDL along with data when the migration fails.
    with db:
        db.executescript("""
        BEGIN IMMEDIATE;
        CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
        CREATE TABLE IF NOT EXISTS files(repo TEXT,path TEXT,hash TEXT,PRIMARY KEY(repo,path));
        CREATE TABLE IF NOT EXISTS chunks(id INTEGER PRIMARY KEY,repo TEXT,path TEXT,
            a INTEGER,b INTEGER,body TEXT,symbol TEXT,vec BLOB,
            FOREIGN KEY(repo,path) REFERENCES files ON DELETE CASCADE);
        CREATE INDEX IF NOT EXISTS byfile ON chunks(repo,path);
        CREATE TABLE IF NOT EXISTS edges(id INTEGER REFERENCES chunks ON DELETE CASCADE,
            kind TEXT,term TEXT,PRIMARY KEY(id,kind,term));
        DROP INDEX IF EXISTS byterm;
        CREATE VIRTUAL TABLE IF NOT EXISTS fts USING fts5(repo,path,symbol,body);
        CREATE TRIGGER IF NOT EXISTS droptext AFTER DELETE ON chunks
            BEGIN DELETE FROM fts WHERE rowid=old.id; END;
        ALTER TABLE files ADD COLUMN stamp TEXT;
        CREATE TABLE embedding_keys(
            id INTEGER PRIMARY KEY REFERENCES chunks ON DELETE CASCADE,
            digest BLOB NOT NULL);
        CREATE INDEX byinput ON embedding_keys(digest);
        CREATE INDEX bysymbol ON chunks(symbol,repo);
        CREATE INDEX bylink ON edges(term,kind,id);
        PRAGMA user_version=1;
        """)


def verify(db):
    with db:
        db.execute("BEGIN IMMEDIATE")
        if (db.execute("PRAGMA quick_check(1)").fetchone() != ("ok",)
                or db.execute("PRAGMA foreign_key_check").fetchone()
                or db.execute("""SELECT 1 FROM chunks c LEFT JOIN fts f ON f.rowid=c.id
                    WHERE f.rowid IS NULL OR c.body IS NOT f.body OR c.path IS NOT f.path
                    OR c.repo IS NOT f.repo OR c.symbol IS NOT f.symbol LIMIT 1""").fetchone()
                or db.execute("SELECT 1 FROM fts WHERE rowid NOT IN (SELECT id FROM chunks) LIMIT 1").fetchone()
                or db.execute("""SELECT 1 FROM chunks WHERE
                    (SELECT v FROM meta WHERE k='model') != 'lexical' AND
                    (vec IS NULL OR length(vec) IS NOT CAST((SELECT v FROM meta WHERE k='width') AS INTEGER))
                    LIMIT 1""").fetchone()):
            raise OperationError("Index inconsistent. Run sync --rebuild or choose fresh private state")
        db.execute("INSERT INTO fts(fts) VALUES('integrity-check')")


def guard(db, digest):
    old = db.execute("SELECT v FROM meta WHERE k='model'").fetchone()
    if old and old[0] != digest:
        raise OperationError("Embedding model changed. Run sync --rebuild or choose fresh private state.")


def batch_vectors(db, inputs, digest):
    keys = [sha256((digest + "\0" + text).encode()).digest() for text in inputs]
    found = {}
    missing = {}
    for key, text in zip(keys, inputs):
        row = db.execute("""SELECT c.vec FROM embedding_keys k JOIN chunks c ON c.id=k.id
                            WHERE k.digest=? LIMIT 1""", (key,)).fetchone()
        if row:
            found[key] = row[0]
        else:
            missing[key] = text
    if missing:
        found.update(zip(missing, llm.embed(list(missing.values())), strict=True))
    return [(key, found[key]) for key in keys]


def replace_file(db, name, rel, hashval, stamp, parts, lexical, digest):
    # Keep old vectors available until replacement chunks have reused them.
    last = db.execute("SELECT coalesce(max(id),0) FROM chunks").fetchone()[0]
    db.execute("""INSERT INTO files(repo,path,hash,stamp) VALUES (?,?,?,?)
                  ON CONFLICT(repo,path) DO UPDATE SET hash=excluded.hash,stamp=excluded.stamp""",
               (name, rel, hashval, stamp))
    for batch in batched(parts, llm.MAX_BATCH):
        vectors = [(None, None)] * len(batch) if lexical else batch_vectors(
            db, [f"{name}/{rel}\n{x[2]}" for x in batch], digest)
        for (a, b, text, sym, edges), (key, vec) in zip(batch, vectors, strict=True):
            if key is not None:
                db.execute("INSERT OR IGNORE INTO meta VALUES ('width',?)", (str(len(vec)),))
                width = int(db.execute("SELECT v FROM meta WHERE k='width'").fetchone()[0])
                if not vec or len(vec) % 4 or width != len(vec):
                    raise OperationError("Embedding width changed")
            row = db.execute("INSERT INTO chunks VALUES(NULL,?,?,?,?,?,?,?)",
                             (name, rel, a, b, text, sym, vec)).lastrowid
            if key is not None:
                db.execute("INSERT INTO embedding_keys VALUES(?,?)", (row, key))
            db.execute("INSERT INTO fts(rowid,repo,path,symbol,body) VALUES(?,?,?,?,?)",
                       (row, name, rel, sym, text))
            if Path(rel).name == "go.mod":
                edges.extend(("module", m) for m in re.findall(r'(?m)^module[ \t]+"?([^"\s]+)', text))
            db.executemany("INSERT INTO edges VALUES(?,?,?)",
                           [(row, kind, value) for kind, value in edges])
    db.execute("DELETE FROM chunks WHERE repo=? AND path=? AND id<=?", (name, rel, last))


def sync(db, repos, state, lexical, *, rebuild=False, full=False):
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
        version = "5-" + ("ast" if parse else "lines") + "-"
        db.execute("BEGIN IMMEDIATE")
        if rebuild:
            db.execute("DELETE FROM files")
            db.execute("DELETE FROM fts")
            db.execute("DELETE FROM meta")
        guard(db, digest)
        db.execute("INSERT OR REPLACE INTO meta VALUES ('model',?)", (digest,))
        for (alias,) in db.execute("SELECT DISTINCT repo FROM files").fetchall():
            if alias not in repos:
                db.execute("DELETE FROM files WHERE repo=?", (alias,))
        for name, root in roots.items():
            changed = skipped = unchanged = removed = 0
            previous_path = ""
            for rel in tracked_paths(root, state):
                if not rel.isprintable():
                    skipped += 1
                    continue
                old = db.execute("SELECT hash,stamp FROM files WHERE repo=? AND path=?",
                                 (name, rel)).fetchone()
                cached = old if old and old[0].startswith(version) and not full else None
                item = source(root, rel, cached)
                if not item:
                    skipped += 1
                    continue
                # Git emits UTF-8 paths in byte order, matching SQLite BINARY.
                # Delete gaps to prune skipped and missing files without a path set.
                removed += db.execute("DELETE FROM files WHERE repo=? AND path>? AND path<?",
                                      (name, previous_path, rel)).rowcount
                previous_path = rel
                hashval, body, stamp = item
                if body is None:
                    unchanged += 1
                    continue
                hashval = version + hashval
                if old and old[0] == hashval:
                    db.execute("UPDATE files SET stamp=? WHERE repo=? AND path=?", (stamp, name, rel))
                    unchanged += 1
                    continue
                parts = chunks(body, parse if rel.endswith(".go") else None)
                replace_file(db, name, rel, hashval, stamp, parts, lexical, digest)
                changed += 1
                if changed % 100 == 0:
                    print(name, changed, "changed files processed", flush=True)
            removed += db.execute("DELETE FROM files WHERE repo=? AND path>?", (name, previous_path)).rowcount
            print(f"{name}: {changed} changed, {unchanged} unchanged, {removed} removed, {skipped} skipped")
        if not lexical and llm.check() != digest:
            raise OperationError("Model changed during sync")
        db.execute("INSERT OR REPLACE INTO meta VALUES ('registry',?)", (registry_digest(repos),))
        db.execute("INSERT OR REPLACE INTO meta VALUES ('synced',?)", (str(time.time()),))
    print("Sync committed.")


def registry_digest(repos):
    return sha256(json.dumps(repos, sort_keys=True).encode()).hexdigest()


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
    scores = ((-math.sumprod(q, memoryview(vec).cast("f")), i) for i,vec in checked())
    return [i for _,i in heapq.nsmallest(64,scores)]


def retrieve(db, question, lexical, repo=None, top=10, hops=1, *, trail=None, release=False,
             registry=None, overview=(), quality=None, stats=None, architecture=False):
    if not question.strip() or len(question.encode()) > 1600:
        raise InputError("Use a question between 1 and 1600 bytes")
    db.execute("BEGIN")
    try:
        if registry is not None and db.execute("SELECT v FROM meta WHERE k='registry'").fetchone() != (registry,):
            raise InputError("Registry changed. Run sync before searching")
        if repo and overview:
            overview = (repo,)
        selected = repo or overview or None
        scope, params = evidence.repo_filter(selected)
        words = dict.fromkeys(x for x in re.findall(r"[\w]{2,}",question.lower()) if x not in STOP)
        ranks = Counter()
        if stats is None:
            stats = {}
        direct = False
        # Exact facts rescue punctuation-rich contracts and qualified identifiers.
        terms = dict.fromkeys(re.findall(r"[\w/][\w./:{}-]*", question))
        for term in [t for t in terms if t.lower() not in STOP][:16]:
            exact = db.execute(f"""SELECT e.id,e.kind FROM edges e JOIN chunks c ON c.id=e.id
                WHERE e.term=? {scope}
                ORDER BY CASE WHEN e.kind IN ('symbol','defines') THEN 0 ELSE 1 END,
                         c.repo,c.path,c.a,e.kind LIMIT 24""", (term.rstrip("."), *params))
            for i, kind in exact:
                ranks[i] = max(ranks[i], 0.032 if kind in ("symbol", "defines") else 0.016)
                if kind in ("symbol", "defines") and re.search(r"[a-z][A-Z]|[._]", term.rstrip(".")):
                    direct = True
        if words:
            expr = " OR ".join('"'+w+'"' for w in list(words)[:32])
            match = db.execute("SELECT rowid FROM fts WHERE fts MATCH ?" + scope +
                " ORDER BY bm25(fts,0.4,1.0,4.0,1.0),rowid LIMIT 64", (expr,*params))
            for n,(i,) in enumerate(match):
                ranks[i] += 1.25/(60+n)
        fast = quality == "quick" and direct and len(overview) < 2
        stats["search"] = "lexical" if lexical else "exact + graph" if fast else "hybrid"
        if not lexical and not fast:
            guard(db, llm.check())
            q = (llm.embed([question], release=True) if release else llm.embed([question]))[0]
            cursor = db.execute("SELECT id,vec FROM chunks WHERE 1"+scope, params)
            for n,i in enumerate(nearest(cursor, q)):
                ranks[i] += 1/(60+n)
        if architecture or len(overview) > 1:
            evidence.seed_overview(db, ranks, overview, question)
        evidence.prioritize(db, ranks, question, before_expansion=True, architecture=architecture)
        evidence.expand(db, ranks, selected, hops, trail)
        evidence.prioritize(db, ranks, question, before_expansion=False, architecture=architecture)
        if trail is not None:
            trail[:] = list(evidence.explain(db, trail))
        rows = evidence.diverse_rows(db, ranks, question, overview)
        if quality == "detailed" and hops:
            rows = evidence.investigate_rows(db, rows, overview, stats, architecture=architecture, question=question)
        return evidence.compact(rows, top, budget=17000 if quality == "detailed" else 14000,
                                per_file=4 if architecture else 2)
    finally:
        db.rollback()


def format_hits(hits, full=True):
    return "\n\n".join(f"[{n}] {repo}/{path}:{a}-{b}"+("\n"+body if full else "")
                        for n,(repo,path,a,b,body) in enumerate(hits,1))


def clean(text):
    return "".join(c for c in text if c.isprintable() or c in "\n\t")


def grounded(answer, count, hits=None):
    answer = clean(answer)
    evidence.verify_claims(answer, hits if hits is not None else [("", "", 0, 0, "")] * count)
    return answer


def check_sources(hits, repos, *, diagram=False, question=""):
    files, parsed = {}, {}
    for repo, path, a, b, text in hits:
        files.setdefault((repo, path), []).append((a, b, text))
    with (analyzer(diagram=True) if diagram else nullcontext()) as parse:
        for (repo, path), ranges in files.items():
            root = local_path(repos[repo], absolute=True)
            item = source(root, path)
            lines = item[1].split("\n") if item else []
            if not item or any("\n".join(lines[a-1:b]) != text for a, b, text in ranges):
                raise OperationError("Evidence changed or unavailable. Run sync before asking")
            if parse and path.endswith(".go"):
                parts = parse(item[1]) or []
                parsed[repo, path] = [part for part in parts
                                      if any(a <= part["End"] and b >= part["Start"] for a, b, _ in ranges)]
    if diagram:
        return flow.build(hits, parsed, question)


def run_search(db, args, repos):
    times = []
    trail = [] if args.cmd == "investigate" else None
    overview = answers.overview_targets(args.question, args.style, args.repo, repos) if args.cmd == "ask" else ()
    draw = args.cmd == "ask" and answers.wants_map(args.question, args.style, overview,
                                                  getattr(args, "diagrams", "auto"))
    architecture = draw or args.cmd == "ask" and answers.needs_overview(args.question, args.style, overview)
    if args.cmd == "ask":
        models = llm.CHAT_MODELS if args.compare else (llm.chat_model(),)
        for tag in models:
            llm.check(chat=True, model=tag)
    quality = getattr(args, "quality", None)
    stats = {}
    for _ in range(getattr(args, "repeat", 1)):
        start = time.monotonic()
        hits = retrieve(db, args.question, args.lexical, args.repo, args.top, args.hops,
                        trail=trail, release=args.cmd == "ask", registry=registry_digest(repos), overview=overview,
                        quality=quality, stats=stats, architecture=architecture)
        times.append(1000 * (time.monotonic() - start))
        if not hits:
            raise InputError("No hits. Check status, sync or broaden your question.")
    if args.cmd == "bench":
        print(f"{len(hits)} excerpts in {statistics.median(times):.3f} ms median "
              f"({len(times)} retrievals, min {min(times):.3f} ms, max {max(times):.3f} ms)")
        print(clean(format_hits(hits, False)))
    elif args.cmd == "ask":
        diagram = check_sources(hits, repos, diagram=draw, question=args.question)
        print(clean(format_hits(hits, False)), flush=True)
        failures = 0
        for tag in models:
            if args.compare:
                print(f"=== {tag} ===", flush=True)
                check_sources(hits, repos)
            start = time.monotonic()
            profile = dict(stats)
            try:
                blocks, skipped = answers.explain(args.question, hits, format_hits(hits), args.style,
                    detailed=quality == "detailed", targets=overview, stats=profile, diagram=diagram, model=tag)
            except OperationError as exc:
                if not args.compare:
                    raise
                print(str(exc), file=sys.stderr)
                failures += 1
                continue
            print(answers.render(blocks, skipped), flush=True)
            if args.stats or args.compare:
                profile.update(search_ms=round(times[0]), answer_ms=round((time.monotonic()-start)*1000),
                               paragraphs=len(blocks), omitted=skipped)
                print(json.dumps(profile, sort_keys=True), file=sys.stderr)
        if failures:
            raise OperationError("Incomplete model comparison. Check the diagnostics above.")
        if diagram:
            print(clean("\n".join(flow.render(diagram))), flush=True)
    else:
        if trail is not None:
            print("Candidate links from indexed evidence" if trail else "No linked evidence found")
            for line in trail:
                print(clean(line))
        print(clean(format_hits(hits)))


def query_chat(state, repos, lexical, request, *, preview=None):
    start = time.monotonic()
    stats = {}
    quality = None if lexical else request.get("quality", "detailed")
    question, history = request["question"], request["history"]
    style, repo = request["style"], request["repo"]
    model = None if lexical else llm.select_chat(request.get("model"))
    history = answers.related_history(question, history, repos)
    query = answers.contextual_query(question, history)
    mode = answers.style_for(question, style)
    overview = answers.overview_targets(question, mode, repo, repos, history)
    draw = answers.wants_map(question, mode, overview, request.get("diagrams", "auto"))
    architecture = draw or answers.needs_overview(question, mode, overview)
    with closing(open_db(state, lexical)) as db:
        hits = retrieve(db, query, lexical, repo, top=12, hops=3 if architecture or mode == "deep" else 2,
                        release=not lexical, registry=registry_digest(repos), overview=overview,
                        quality=quality, stats=stats, architecture=architecture)
    if not hits:
        raise InputError("No matching code. Try a specific function, file or topic.")
    diagram = check_sources(hits, repos, diagram=draw, question=question)
    stats["search_ms"] = round((time.monotonic() - start) * 1000)
    result = {"hits": hits, "blocks": [], "skipped": 0, "stats": stats}
    if overview:
        result["scope"] = overview
    if diagram:
        result["diagram"] = diagram
    if not lexical:
        result["model"] = model
        if preview:
            preview(result)
        start = time.monotonic()
        try:
            result["blocks"], result["skipped"] = answers.explain(
                question, hits, format_hits(hits), style, history, detailed=quality == "detailed",
                targets=overview, stats=stats, diagram=diagram, progress=preview, model=model)
        except answers.RejectedAnswer as exc:
            result["warning"] = str(exc)
            result["outline"] = evidence.outline(hits)
        except OperationError as exc:
            # The evidence remains useful if chat or validation failed.
            result["warning"] = str(exc)
        if diagram and result["blocks"] and quality == "detailed" and not result.get("outline"):
            notes = flow.reading_guide(diagram, hits, result["blocks"])
            if notes:
                result["outline"] = notes
        stats["answer_ms"] = round((time.monotonic() - start) * 1000)
    return result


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
    sync_parser = sub.add_parser("sync")
    sync_parser.add_argument("--full", action="store_true", help="rehash even when file metadata matches")
    sync_parser.add_argument("--rebuild", action="store_true", help="replace this index in one transaction")
    sync_parser.add_argument("--interval", type=int, help="seconds between foreground syncs (minimum 30)")
    sync_parser.add_argument("--runs", type=int, default=1, help="bounded number of syncs (1–100)")
    overview = sub.add_parser("overview", help="summarize repositories and top-level directories")
    overview.add_argument("--repo")
    graph = sub.add_parser("graph", help="show indexed roles for an exact symbol or contract")
    graph.add_argument("term")
    graph.add_argument("--repo")
    graph.add_argument("--top", type=int, choices=range(1, 101), default=20, metavar="N")
    for cmd in ("verify","status","doctor","map"):
        sub.add_parser(cmd)
    chat = sub.add_parser("chat", help="launch a private chat UI in a local browser")
    chat.add_argument("--port", type=int, default=0, help="loopback port (default: choose a free port)")
    chat.add_argument("--no-open", action="store_true", help="print the private URL without opening it")
    add = sub.add_parser("add-repo")
    add.add_argument("alias")
    add.add_argument("path")
    for cmd in ("context","ask","bench","investigate"):
        search = sub.add_parser(cmd)
        search.add_argument("question")
        search.add_argument("--repo")
        search.add_argument("--top",type=int,choices=range(1,21),default=10)
        search.add_argument("--hops", type=int, choices=range(5 if cmd == "investigate" else 3),
                            default=3 if cmd == "investigate" else 1)
        if cmd == "ask":
            search.add_argument("--style", choices=answers.STYLES, default="auto")
            search.add_argument("--quality", choices=("detailed", "quick"), default="detailed")
            search.add_argument("--diagrams", choices=("auto", "off", "on"), default="auto")
            search.add_argument("--stats", action="store_true", help="print timing and source checks on stderr")
            search.add_argument("--compare", action="store_true", help="compare local 12B and 26B on identical excerpts")
        if cmd == "bench":
            search.add_argument("--repeat", type=int, choices=range(1, 21), default=1, metavar="N")
    a = p.parse_args()
    if sys.version_info < (3,12) or sys.byteorder!="little":
        raise InputError("Python 3.12+ on little-endian hardware required")
    if a.cmd == "doctor":
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("CREATE VIRTUAL TABLE checkfts USING fts5(body)")
        print(f"Python {sys.version.split()[0]}, SQLite {sqlite3.sqlite_version}, schema {SCHEMA}")
        print("SQLite FTS5 OK. Engine:", "Go" if engine_available() else "Python fallback")
        if not a.lexical:
            llm.check(chat=True)
            print("Embedding dimensions:",len(llm.embed(["test"], release=True)[0])//4)
            print(f"Checking local chat with {llm.chat_model()}...", flush=True)
            llm.check_chat()
            print("Local chat OK. 2 + 3 = 5")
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
    if a.cmd == "chat":
        import chat_server
        chat_server.serve(state, repos, a.lexical, a.port, not a.no_open, query_chat)
        return
    with closing(open_db(state,a.lexical)) as db:
        if a.cmd == "sync":
            if (not 1 <= a.runs <= 100 or (a.runs > 1 and (not a.interval or a.rebuild))
                    or (a.interval is not None and (a.runs == 1 or not 30 <= a.interval <= 86400))):
                raise InputError("Use --runs 2–100 with --interval 30–86400 and no --rebuild for repeat sync")
            for run in range(a.runs):
                if run:
                    time.sleep(a.interval)
                    if state_path() != state or read_registry(state) != repos:
                        raise OperationError("Registry changed. Restart sync")
                sync(db, repos, state, a.lexical, rebuild=a.rebuild, full=a.full)
            return
        if a.cmd == "verify":
            verify(db)
            print(f"Index checks passed. Schema {SCHEMA}.")
            return
        if a.cmd in ("ask", "context", "investigate", "bench"):
            run_search(db, a, repos)
            return
        db.execute("BEGIN")
        current = db.execute("SELECT v FROM meta WHERE k='registry'").fetchone()
        if current != (registry_digest(repos),):
            if a.cmd != "status":
                raise InputError("Registry or index version changed. Run sync for this index")
            print("Sync required for this registry.")
        if a.cmd == "overview":
            for name in ([a.repo] if a.repo else sorted(repos)):
                for line in evidence.overview(db, name, cross_repo=a.repo is None):
                    print(clean(line))
        elif a.cmd == "graph":
            lines = list(evidence.graph(db, a.term, a.repo, a.top))
            if not lines:
                raise InputError("No matching term. Try context or sync")
            print(clean("\n".join(lines)))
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
