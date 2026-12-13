"""Build bounded diagrams from the displayed source, independently of model output."""
from collections import defaultdict
import re

import evidence

BOUNDARIES = {"serves": "route", "requests": "request", "produces": "publish",
              "consumes": "listen", "writes": "write", "reads": "read"}
ACTIONS = {"invoke": "calls", "branch": "condition", "return": "exit", "argument": "passes"}
GO_FUNC = re.compile(r"(?m)^\s*func\s+(?:\([^)]*\)\s*)?(\w+)\s*(?:\[|\()")


def edge(left, label, right, refs, *, possible=False, line=None):
    return dict(left=left, label=label, right=right, sources=refs, possible=possible, line=line)


def visible_facts(hit, parts):
    """Do not import names or relationships from outside a verified range."""
    _, path, start, end, body = hit
    lines = body.split("\n")
    if parts:
        names = set(GO_FUNC.findall(body))
        for part in parts:
            if part["Start"] > end or part["End"] < start:
                continue
            name = part["Name"]
            caller = name if name in names and start <= part["Start"] else path
            for fact in part.get("Facts") or ():
                kind, term, n = fact["Kind"], fact["Term"], fact["Line"]
                if not start <= n <= end or kind not in BOUNDARIES and kind not in ACTIONS:
                    continue
                line = lines[n - start].strip()
                if kind in ("branch", "return"):
                    token = r"\b(if|switch|select|for)\b" if kind == "branch" else r"\breturn\b"
                    match = re.search(token, line)
                    if not match:
                        continue
                    term = line[match.start():].split("{" if kind == "branch" else "}", 1)[0].strip()
                if term and term.isprintable() and term in line:
                    yield caller, kind, term, n, False
    # Fallbacks are textual hints, never resolved calls or SQL execution.
    if not path.endswith((".go", ".py", ".ts", ".js", ".java", ".rs", ".sql", ".tsx")):
        return
    for n, line in enumerate(lines, start):
        if line.lstrip().startswith(("//", "#", "--", "/*", "*")):
            continue
        if not parts:
            for method, arg in evidence.CALL.findall(line):
                kind = evidence.ROLE.get(method.lower())
                if kind in BOUNDARIES and arg.isprintable():
                    yield path, kind, arg, n, True
        if re.search(r"\b(select|update|insert|delete)\b", line, re.I):
            for action, table in evidence.DB_TERM.findall(line):
                kind = "reads" if action.lower() in ("from", "join") else "writes"
                yield path, kind, table, n, True


def candidate_path(links):
    """One bounded path of same-repository name matches. Do not join event peers."""
    best = []

    def extend(node, path, visited):
        nonlocal best
        if len(path) > len(best):
            best = path
        if len(path) == 4:
            return
        for target, item in links.get(node, [])[:4]:
            if target not in visited:
                extend(target, path + [item], visited | {target})

    for node in links:
        extend(node, [], {node})
    return best


def build(hits, parsed):
    contracts, definitions = defaultdict(list), defaultdict(list)
    components, code, calls, files = [], [], [], {}
    for i, hit in enumerate(hits, 1):
        repo, path, _, _, body = hit
        if evidence.is_test(path):
            continue
        files.setdefault((repo, path), i)
        names = (GO_FUNC if path.endswith(".go") else evidence.DEF).findall(body)
        for name in names[:8]:
            definitions[repo, name].append(i)
        steps = []
        for caller, kind, term, line, possible in visible_facts(hit, parsed.get((repo, path))):
            if kind in BOUNDARIES:
                contracts[kind, term].append((repo, i, line, possible))
            elif kind in ("invoke", "argument") and caller != path:
                calls.append((i, caller, kind, term.rsplit(".", 1)[-1]))
            if kind == "invoke" and term in ("len", "make", "append", "string", "int", "new"):
                continue
            label = BOUNDARIES.get(kind) or ACTIONS[kind]
            steps.append(edge(caller, label, term, [i], possible=possible, line=line))
        steps.sort(key=lambda item: item["line"])
        # Keep the exit visible even in a long handler.
        if len(steps) > 5:
            steps = steps[:4] + steps[-1:]
        if not steps and names:
            steps.append(edge(path, "declares", names[0], [i], possible=not parsed.get((repo, path))))
        code.extend(steps)

    # Draw separate edges. Even two matching contracts in one service do
    # not establish that its listener invokes its publisher.
    paired = set()
    for kind, peer in evidence.PAIRS[:3]:
        for (role, term), origins in contracts.items():
            if role != kind:
                continue
            for repo, i, _, _ in origins[:4]:
                for other, j, _, _ in contracts.get((peer, term), [])[:4]:
                    if repo != other and (repo, term, other) not in paired:
                        paired.add((repo, term, other))
                        components.append(edge(repo, term, other, [i, j], possible=True))
    seen = set()
    for (kind, term), entries in contracts.items():
        for repo, i, line, possible in entries:
            if (repo, kind, term) in seen or any(term == t and repo in (a, b) for a, t, b in paired):
                continue
            seen.add((repo, kind, term))
            inbound = kind in ("serves", "consumes", "reads")
            left, right = (term, repo) if inbound else (repo, term)
            components.append(edge(left, BOUNDARIES[kind], right, [i], possible=possible, line=line))
    links = defaultdict(list)
    for i, caller, kind, name in calls:
        repo, path = hits[i-1][:2]
        dest = definitions.get((repo, name), [])
        if len(dest) != 1 or dest[0] == i:
            continue
        # A registration passes an argument. It does not invoke the handler here.
        label = "argument" if kind == "argument" else "call"
        links[i, caller].append(((dest[0], name), edge(caller, label, name, [i, dest[0]], possible=True)))
        other = hits[dest[0]-1][1]
        if path != other and (repo, path, other) not in seen:
            seen.add((repo, path, other))
            components.append(edge(path, label + " · " + name, other, [i, dest[0]], possible=True))
    covered = {hits[i-1][0] for item in components for i in item["sources"]}
    for (repo, path), i in files.items():
        if repo not in covered:
            components.append(edge(repo, "contains", path, [i]))
    return {"system": components[:10], "code": code[:24], "path": candidate_path(links)}


def render(diagram):
    for key, title in (("path", "Possible local path by name"), ("system", "Service map"),
                       ("code", "Implementation map")):
        if key == "path" and not diagram.get(key):
            continue
        yield title
        if not diagram[key]:
            yield "  No supported links in these excerpts."
        for item in diagram[key]:
            refs = " ".join(f"[{i}]" for i in item["sources"])
            arrow = " ⇢ " if item["possible"] else " → "
            line = f' L{item["line"]}' if item["line"] else ""
            yield f'  {item["left"]} — {item["label"]}{arrow}{item["right"]}  {refs}{line}'
    yield "⇢ marks a possible match. An argument is not a call. Verify runtime wiring separately."


def reading_guide(diagram, hits, blocks):
    """Give concrete reading directions for boundaries the explanation missed."""
    cited = {hits[i-1][0] for block in blocks for i in block["sources"]}
    has_flow = any(block["section"] == "Execution flow" for block in blocks)
    helps = {
        "route": "A router associates a path with a handler. Follow the handler argument to find the request logic.",
        "request": "A request names a destination. Check how the client chooses the host and handles the response.",
        "publish": "A publisher announces work. Look for a matching subscription and check how delivery is configured.",
        "listen": "A listener registers interest in a message. Follow the callback to see which work actually runs.",
        "write": "A SQL write can change stored state. Check the transaction boundary and what happens on failure.",
        "read": "A SQL read gets data for later steps. Follow the result and the empty-result branch.",
    }
    notes, seen = [], set()
    for item in diagram["code"]:
        i = item["sources"][0]
        repo = hits[i-1][0]
        role = item["label"]
        if role not in helps or (repo, role) in seen or (has_flow and repo in cited):
            continue
        seen.add((repo, role))
        notes.append({"text": f'{repo} · {item["left"]} has a {role} pattern for {item["right"]}. ' + helps[role],
                      "sources": [i]})
        if len(notes) == 5:
            break
    return notes
