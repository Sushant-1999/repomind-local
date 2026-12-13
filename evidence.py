"""Static, line-addressable evidence. No inferred link implies runtime wiring."""
from collections import Counter
from itertools import islice
import re

from safety import OperationError

# Search in both directions for impact analysis. Prefer explicit roles to
# short-name or shared-string matches.
PAIRS = (("produces", "consumes"), ("requests", "serves"), ("writes", "reads"),
         ("sets", "config"), ("requires", "module"), ("calls", "defines"), ("literal", "literal"))
PEER = {a: b for pair in PAIRS for a, b in (pair, pair[::-1])}
ROLE = {"send": "produces", "emit": "produces", "publish": "produces",
        "subscribe": "consumes", "listen": "consumes", "consume": "consumes",
        "handlefunc": "serves", "route": "serves", "getenv": "config", "setenv": "sets"}
DB_TERM = re.compile(r"\b(from|join|update|insert\s+into|delete\s+from)\s+([\w.]+)", re.I)
CALL = re.compile(r"""\b(\w+)\s*\(\s*["'`]([^"'`\n]{1,160})["'`]""")
DEF = re.compile(r"(?m)^\s*(?:async\s+)?(?:def|class|function|func)\s+(\w+)")
GO_FUNC = re.compile(r"(?m)^\s*func\s+(?:\([^)]*\)\s*)?(\w+)\s*(?:\[|\()")


def facts(text, info, start, end):
    result = set()
    if "Facts" in info:
        for item in info["Facts"] or ():
            term = item["Term"]
            if start <= item["Line"] <= end and term.isprintable():
                result.add((item["Kind"], term))
                if item["Kind"] == "symbol":
                    result.add(("defines", term.rsplit(".", 1)[-1]))
    else:
        if info.get("Name") and info["Name"] in text:
            result.add(("defines", info["Name"]))
        result.update(("calls", c) for c in info.get("Calls") or () if c in text)
        result.update(("defines", name) for name in DEF.findall(text))
        for name, arg in CALL.findall(text):
            if name.lower() in ROLE:
                result.add((ROLE[name.lower()], arg))
        for name in re.findall(r"\b([A-Za-z_]\w*)\s*\(", text):
            if ("defines", name) not in result and name not in {"if", "for", "while", "switch"}:
                result.add(("calls", name))
    if re.search(r"\b(select|update|insert|delete)\b", text, re.I):
        for action, table in DB_TERM.findall(text):
            result.add(("reads" if action.lower() in ("from", "join") else "writes", table))
    for kind, term in tuple(result):
        if kind == "imports":
            parts = term.split("/")
            for n in range(1, min(12, len(parts)) + 1):
                result.add(("requires", "/".join(parts[:n])))
    return result


def repo_filter(scope):
    if not scope:
        return "", ()
    params = (scope,) if isinstance(scope, str) else tuple(scope)
    return " AND repo IN (" + ",".join("?" for _ in params) + ")", params


def neighbors(db, chunk, scope=None):
    clause, params = repo_filter(scope)
    terms = db.execute("""SELECT kind,term FROM edges WHERE id=? AND kind IN
        ('produces','consumes','serves','requests','reads','writes','sets','config','calls','defines','literal','requires','module')
        ORDER BY CASE WHEN kind='literal' THEN 2 WHEN kind IN ('calls','defines') THEN 1 ELSE 0 END,
                 kind,term LIMIT 24""", (chunk,))
    seen = {chunk}
    for kind, term in terms:
        peer = PEER[kind]
        rows = db.execute(f"""SELECT e.id FROM edges e JOIN chunks c ON e.id=c.id
            WHERE e.term=? AND e.kind=? {clause} AND e.id!=?
            ORDER BY e.id LIMIT 12""", (term, peer, *params, chunk))
        for (other,) in rows:
            if other in seen:
                continue
            seen.add(other)
            yield other, kind, term, peer
            if len(seen) == 13:
                return


def expand(db, ranks, scope, hops, trail):
    frontier = [i for i, _ in ranks.most_common(3 if trail is not None else 6)]
    visited = set()
    linked_seeds = Counter()
    for depth in range(1, hops + 1):
        extra = Counter()
        reasons = {}
        visited.update(frontier)
        for i in frontier:
            for other, kind, term, peer in neighbors(db, i, scope):
                if other in visited:
                    # A listener already in the initial semantic results should
                    # still benefit from a strong matching producer (and vice versa).
                    if depth == 1 and kind not in ("calls", "defines", "literal"):
                        linked_seeds[other] = max(linked_seeds[other], min(0.019, ranks[i] * 0.9))
                    if trail is not None and depth == 1 and i < other:
                        trail.append((depth, i, kind, term, peer, other))
                    continue
                strength = 0.55 if kind == "literal" else 0.75 if kind in ("calls", "defines") else 0.9
                extra[other] += ranks[i] * strength
                reasons.setdefault(other, (depth, i, kind, term, peer))
        frontier = [i for i, _ in extra.most_common(8)]
        if not frontier:
            break
        for i in frontier:
            ranks[i] += min(0.019, extra[i])
            if trail is not None:
                trail.append((*reasons[i], i))
    ranks.update(linked_seeds)


def location(db, chunk):
    repo, path, a, b = db.execute("SELECT repo,path,a,b FROM chunks WHERE id=?", (chunk,)).fetchone()
    return f"{repo}/{path}:{a}-{b}"


def explain(db, trail):
    for depth, src, kind, term, peer, dst in trail:
        yield f"Step {depth}  {location(db, src)} ({kind} {term}) ↔ {location(db, dst)} ({peer})"


def graph(db, term, scope, limit):
    rows = db.execute("""SELECT e.id,e.kind FROM edges e JOIN chunks c ON e.id=c.id
        WHERE term=? AND (? IS NULL OR c.repo=?) ORDER BY c.repo,c.path,c.a,e.kind LIMIT ?""",
        (term, scope, scope, limit))
    for chunk, kind in rows:
        yield f"{location(db, chunk)}  {kind}  {term}"


def overview(db, repo, *, cross_repo=True):
    yield repo
    for folder, files, symbols in db.execute("""
        SELECT CASE WHEN instr(path,'/')=0 THEN '.' ELSE substr(path,1,instr(path,'/')-1) END,
               count(DISTINCT path),count(DISTINCT nullif(symbol,''))
        FROM chunks WHERE repo=? GROUP BY 1 ORDER BY 2 DESC,1 LIMIT 30""", (repo,)):
        yield f"  {folder}  {files} files, {symbols} symbols"
    for kind, count in db.execute("""SELECT kind,count(DISTINCT term) FROM edges JOIN chunks USING(id)
            WHERE repo=? AND kind NOT IN ('literal','calls','selector','symbol','requires')
            GROUP BY kind ORDER BY kind""", (repo,)):
        yield f"  {kind} ({count} distinct)"
        for chunk, term in db.execute("""SELECT id,term FROM edges JOIN chunks USING(id)
                WHERE repo=? AND kind=? ORDER BY path,a,term LIMIT 3""", (repo, kind)):
            yield f"    {term}  {location(db, chunk)}"


    if cross_repo:
        for kind, peer in PAIRS[:5]:
            rows = db.execute("""SELECT x.id,x.term,y.id FROM edges x JOIN chunks a ON x.id=a.id
                JOIN edges y ON x.term=y.term JOIN chunks b ON y.id=b.id
                WHERE a.repo=? AND b.repo!=a.repo AND x.kind=? AND y.kind=?
                LIMIT 3""", (repo, kind, peer))
            for src, term, dst in rows:
                yield f"  Candidate {kind} {term} at {location(db, src)} ↔ {peer} at {location(db, dst)}"


def compact(rows, top, budget=14000, per_file=2):
    hits = []
    counts = Counter()
    for repo, path, a, b, body in rows:
        if counts[repo, path] >= per_file:
            continue
        # Trim overlap from lower-ranked chunks while preserving physical lines.
        lines = body.split("\n")
        for r, p, lo, hi, _ in hits:
            if (r, p) != (repo, path) or hi < a or lo > b:
                continue
            if lo <= a:
                lines = lines[hi - a + 1:]
                a = hi + 1
            else:
                lines = lines[:lo - a]
                b = lo - 1
        body = "\n".join(lines)
        if not body.strip():
            continue
        size = len(f"[{len(hits)+1}] {repo}/{path}:{a}-{b}\n{body}\n\n".encode())
        if size > budget:
            continue
        hits.append((repo, path, a, b, body))
        budget -= size
        counts[repo, path] += 1
        if len(hits) >= top:
            break
    return hits


def verify_claims(answer, hits):
    """Reject uncited lines and invented code quotes. This cannot prove entailment."""
    if not answer.strip():
        raise OperationError("Empty answer. Inspect context instead")
    for line in answer.splitlines():
        if not line.strip():
            continue
        refs = re.findall(r"\[([0-9]+)\]", re.sub(r"`[^`]+`", "", line))
        if (not refs or not re.search(r"\[[0-9]+\][.!?]?\s*$", line)
                or any(len(ref) > 3 or not 1 <= int(ref) <= len(hits) for ref in refs)):
            raise OperationError("Missing or invalid citation numbers. Inspect context instead.")
        excerpts = [hits[int(ref)-1] for ref in refs]
        if any(h[4] for h in excerpts):
            anchors = set(re.findall(r"\w{3,}", line.lower())) - {"the", "and", "from", "this", "that", "for"}
            if not all(anchors.intersection(re.findall(r"\w{3,}", (r+" "+p+" "+body).lower()))
                       for r, p, _, _, body in excerpts):
                raise OperationError("Claim lacks a matching source term. Inspect context instead.")
        for quote in re.findall(r"`([^`]+)`", line):
            if not any(quote in body or quote in f"{repo}/{path}" for repo, path, _, _, body in excerpts):
                raise OperationError("Quoted code missing from cited evidence. Inspect context instead.")


def is_test(path):
    return bool(re.search(r"(^|/)(tests?|__tests__|test_[^/]+)(/|$)|(?:_test|\.test|\.spec)\.", path, re.I))


OPERATIONS = re.compile(r"\b(?:logs?|logger|logging|metrics?|telemetry|health\w*|readiness|liveness|"
                        r"readyz?|probes?|tracing|observability|prometheus|pprof)\b", re.I)
SUPPORT_FILE = re.compile(r"(?:^|/)(?:log(?:ger|ging)?|metrics?|telemetry|observability|tracing|healthz?|"
                          r"readiness|liveness|pprof)(?:[./_-]|$)", re.I)
PROBE = re.compile(r"(?:^|/)(?:health(?:check|z)?|readyz?|livez?|metrics|readiness|liveness|ping|debug|pprof)"
                   r"(?:/|$)", re.I)


def support_file(path, question):
    if path.rsplit("/", 1)[-1].lower() in ("agents.md", "claude.md", "copilot-instructions.md"):
        return path.rsplit("/", 1)[-1].lower() not in question.lower()
    return SUPPORT_FILE.search(path) and not OPERATIONS.search(question)


def seed_overview(db, ranks, targets, question=""):
    """Give broad questions entry points even if the word 'architecture' is absent."""
    clause, params = repo_filter(targets)
    for alias in targets:
        categories = set()
        for i, path, symbol in db.execute("""SELECT id,path,symbol FROM chunks WHERE repo=? AND
                (path IN ('README.md','docs/ARCHITECTURE.md','main.py','index.ts','index.js','main.rs')
                 OR symbol IN ('main','RegisterRoutes','SetupRouter','setupRoutes','SetupRoutes','NewServer','RegisterHandlers'))
                 ORDER BY a,path LIMIT 32""", (alias,)):
            category = "docs" if path.endswith(".md") else "setup" if symbol and symbol != "main" else "entry"
            if category not in categories and not is_test(path) and not support_file(path, question):
                categories.add(category)
                ranks[i] = max(ranks[i], 0.045 if len(targets) == 1 else 0.029)
        # Sample a few distinct boundary roles in path order. Expansion can then
        # reach their counterparts when scope permits.
        seen = set()
        for i, kind, term, path in db.execute("""SELECT c.id,e.kind,e.term,c.path FROM chunks c JOIN edges e USING(id)
                WHERE c.repo=? AND e.kind IN ('serves','consumes','produces','requests','writes','reads')
                ORDER BY c.path,c.a,e.kind,e.term LIMIT 128""", (alias,)):
            if is_test(path) or support_file(path, question):
                continue
            if kind == "serves" and PROBE.search(term) and not OPERATIONS.search(question):
                continue
            if kind not in seen:
                ranks[i] = max(ranks[i], 0.040 if len(targets) == 1 else 0.022)
                seen.add(kind)
            if len(targets) > 1 and kind in ("produces", "requests", "writes"):
                peers = db.execute(f"""SELECT e.id FROM edges e JOIN chunks c USING(id)
                    WHERE e.term=? AND e.kind=? AND repo!=? {clause} ORDER BY e.id LIMIT 3""",
                                   (term, PEER[kind], alias, *params))
                for (other,) in peers:
                    ranks[i] = max(ranks[i], 0.048)
                    ranks[other] = max(ranks[other], 0.048)


def balanced(db, ranks, targets):
    """Interleave ranked IDs, without loading candidate bodies into memory."""
    ids = [i for i, _ in ranks.most_common()]
    if len(targets) < 2:
        return ids
    owners = {}
    for offset in range(0, len(ids), 256):
        batch = ids[offset:offset+256]
        slots = ",".join("?" for _ in batch)
        owners.update(db.execute(f"SELECT id,repo FROM chunks WHERE id IN ({slots})", batch))
    counts = Counter()

    position = {}
    for i in ids:
        counts[owners[i]] += 1
        position[i] = counts[owners[i]]
    return sorted(ids, key=position.get)


def prioritize(db, ranks, question, *, before_expansion, architecture=False):
    """Prefer relevant application code and retain distinct implementation paths."""
    if not ranks or re.search(r"\b(tests?|testing|fixtures?|specs?|mocks?)\b|_test\.", question, re.I):
        return
    tokens = set(re.findall(r"[\w.-]+", question.lower()))
    # Batch metadata reads so scoring never fetches all candidate source bodies.
    ids = list(ranks)
    for offset in range(0, len(ids), 256):
        batch = ids[offset:offset+256]
        slots = ",".join("?" for _ in batch)
        for i, repo, path, symbol in db.execute(
                f"SELECT id,repo,path,symbol FROM chunks WHERE id IN ({slots})", batch):
            if architecture and support_file(path, question):
                del ranks[i]
            elif is_test(path):
                ranks[i] *= 0.28 if before_expansion else 0.35
            elif before_expansion:
                if repo.lower() in tokens:
                    ranks[i] *= 1.8
                if symbol and symbol.lower() in tokens:
                    ranks[i] *= 1.3


def diverse_rows(db, ranks, question, targets=()):
    # When many adapters implement the same method, reserve room for callers,
    # callees and other files before filling with more copies of that method.
    repeated, counts = [], Counter()
    compare = re.search(r"\b(compare|variants|implementations|differences|versus|vs)\b", question, re.I)
    for i in balanced(db, ranks, targets):
        row = db.execute("SELECT repo,path,a,b,body,symbol FROM chunks WHERE id=?", (i,)).fetchone()
        symbol = row[-1]
        if (not symbol and re.fullmatch(r"\s*package\s+\w+\s*", row[4])
                and not re.search(r"\bpackage\b", question, re.I)):
            continue
        counts[symbol] += 1
        if symbol and not compare and counts[symbol] > 3:
            repeated.append(i)
        else:
            yield row[:-1]
    for i in repeated:
        yield db.execute("SELECT repo,path,a,b,body FROM chunks WHERE id=?", (i,)).fetchone()


REGISTRATION = re.compile(r"""(?i)\b(handle(?:func)?|route|get|post|put|patch|delete|subscribe|listen|consume|on)"""
                          r"""\s*\(\s*["'`]([^"'`\n]{1,160})["'`]\s*,\s*([^;{}\n]{1,300})""")


def registrations(body, question):
    """Textual candidates for indexed lookups. Only the live Go parser establishes call arguments."""
    candidates = []
    for match in REGISTRATION.finditer(body):
        method, path, args = match.groups()
        if PROBE.search(path) and not OPERATIONS.search(question):
            continue
        # Take the last argument, including common one-level middleware wrappers.
        args = args.split("//", 1)[0].split(").")[0].rsplit(",", 1)[-1]
        names = re.findall(r"\b[A-Za-z_]\w*\b", args)
        if not names or names[-1] in ("func", "nil", "true", "false"):
            continue
        handler = names[-1]
        explicit = path.lower() in question.lower() or handler.lower() in question.lower()
        action = method.lower() in ("post", "put", "patch", "subscribe", "consume", "listen")
        candidates.append((not explicit, not action, match.start(), path, handler))
    return sorted(candidates)


def request_hint(hits, question):
    """Keep both teaching passes focused on the same candidate operation."""
    definitions = {(repo, name) for repo, path, _, _, body in hits
                   if path.endswith(".go") and not is_test(path)
                   for name in GO_FUNC.findall(body)}
    candidates = [((rank[0], (hit[0], rank[4]) not in definitions, rank[1]), i, rank[3], rank[4])
                  for i, hit in enumerate(hits, 1)
                  if hit[1].endswith(".go") and not is_test(hit[1])
                  for rank in registrations(hit[4], question)]
    if not candidates:
        return ""
    _, i, path, handler = min(candidates, key=lambda row: row[0])
    return f"Possible example in excerpt {i}: {path} with {handler}. Check the binding before tracing it."


def follow_handlers(db, seeds, seen, stats, question=""):
    """Follow registration arguments and named calls without guessing between implementations."""
    frontier = sorted(seeds, key=lambda row: not registrations(row[4], question))
    inspected = set()
    for _ in range(3):
        next_rows = []
        for repo, path, _, _, body in frontier:
            if is_test(path) or not path.endswith(".go"):
                continue
            names = [candidate[-1] for candidate in registrations(body, question)]
            names.extend(re.findall(r"\b([a-zA-Z_]\w{2,})\s*\(", body))
            for name in list(dict.fromkeys(names))[:10]:
                if (repo, name) in inspected or name in ("func", "len", "make", "append", "new"):
                    continue
                if not OPERATIONS.search(question) and name.lower() in (
                        "info", "infof", "debug", "debugf", "warn", "warnf", "error", "errorf", "fatal", "log"):
                    continue
                inspected.add((repo, name))
                found = db.execute("""SELECT repo,path,a,b,body FROM chunks WHERE symbol=? AND repo=?
                                      ORDER BY path,a LIMIT 8""", (name, repo)).fetchall()
                matches = [row for row in found if row[1].endswith(".go") and not is_test(row[1])
                           and not support_file(row[1], question)
                           and name in GO_FUNC.findall(row[4])]
                if len(found) == 8 or len(matches) != 1 or matches[0][:3] in seen:
                    continue
                seen.add(matches[0][:3])
                next_rows.append(matches[0])
                stats["followed"] = stats.get("followed", 0) + 1
                yield matches[0]
                if stats["followed"] >= 5:
                    return
                break
        frontier = next_rows


def investigate_rows(db, rows, targets, stats, *, architecture=False, question=""):
    """Follow a few implementation references without another embedding or vector scan."""
    seeds = list(islice(rows, max(4 if architecture else 3, len(targets))))
    yield from seeds
    seen = {(r, p, a) for r, p, a, _, _ in seeds}
    if architecture:
        for row in follow_handlers(db, seeds, seen, stats, question):
            yield row
            seeds.append(row)
    looked_up = set()
    # Names in signatures and message constructors often lead to payload types
    # that have no call edge. Only follow unambiguous local definitions.
    for repo, path, _, end, body in seeds:
        if is_test(path) or not path.endswith(".go"):
            continue
        names = dict.fromkeys(re.findall(r"\b[A-Z][A-Za-z0-9_]{2,}\b", body))
        for name in list(names)[:12]:
            if (repo, name) in looked_up:
                continue
            looked_up.add((repo, name))
            found = db.execute("""SELECT repo,path,a,b,body FROM chunks WHERE symbol=? AND repo=?
                                  ORDER BY path,a LIMIT 3""", (name, repo)).fetchall()
            matches = [row for row in found if not is_test(row[1]) and row[1].endswith(".go")
                       and not (architecture and support_file(row[1], question))
                       and re.search(r"\b(?:type|const|var)\s+" + re.escape(name) + r"\b", row[4])]
            if len(matches) == 1 and matches[0][:3] not in seen:
                seen.add(matches[0][:3])
                stats["definitions"] = stats.get("definitions", 0) + 1
                yield matches[0]
                break
        # Follow an overlapping chunk of the same long declaration.
        if body.count("{") > body.count("}"):
            next_row = db.execute("""SELECT repo,path,a,b,body FROM chunks
                WHERE repo=? AND path=? AND a<=? AND b>? ORDER BY a LIMIT 1""",
                                  (repo, path, end, end)).fetchone()
            if next_row and next_row[:3] not in seen:
                seen.add(next_row[:3])
                yield next_row
    for row in rows:
        if row[:3] not in seen:
            yield row


def event_matches(hits):
    roles = {}
    # Match within the actual, overlap-trimmed excerpts the reader can inspect.
    for i, (repo, path, _, _, body) in enumerate(hits, 1):
        if is_test(path) or not path.endswith((".go", ".py", ".ts", ".js", ".java", ".rs")):
            continue
        for name, term in CALL.findall(body):
            role = ROLE.get(name.lower())
            if role in ("produces", "consumes") and term.isprintable():
                roles.setdefault((role, term), {}).setdefault(repo, (i, name))
    for (role, term), origins in roles.items():
        if role != "produces":
            continue
        for sender, (i, send) in origins.items():
            for receiver, (j, listen) in roles.get(("consumes", term), {}).items():
                if sender == receiver:
                    continue
                yield i, j, f"{sender} contains {send} and {receiver} contains {listen} with the same argument “{term}”."


def outline(hits):
    """Describe literal source patterns only, independently of generated text."""
    notes, covered = [], set()
    for i, j, match in islice(event_matches(hits), 4):
        notes.append({"text": match + " This suggests a possible event link. "
                      "Check the broker and subscription configuration to verify delivery.",
                      "sources": [i, j]})
        covered.update((hits[i - 1][0], hits[j - 1][0]))
    for i, (repo, path, a, b, body) in enumerate(hits, 1):
        if repo in covered:
            continue
        covered.add(repo)
        names = DEF.findall(body)[:3]
        detail = " Look for " + ", ".join(names) + "." if names else ""
        notes.append({"text": f"Inspect {repo}/{path} lines {a}–{b}." + detail, "sources": [i]})
    return notes
