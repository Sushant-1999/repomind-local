"""Build bounded diagrams from the displayed source, independently of model output."""
from collections import defaultdict
import re

import evidence

BOUNDARIES = {"serves": "route", "requests": "request", "produces": "publish",
              "consumes": "listen", "writes": "write", "reads": "read"}
ACTIONS = {"invoke": "calls", "branch": "condition", "return": "exit", "argument": "passes"}


def edge(left, label, right, refs, *, possible=False, line=None):
    return dict(left=left, label=label, right=right, sources=refs, possible=possible, line=line)


def visible_facts(hit, parts):
    """Do not import names or relationships from outside a verified range."""
    _, path, start, end, body = hit
    lines = body.split("\n")
    if parts:
        names = set(evidence.GO_FUNC.findall(body))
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


def bindings(hit, parts):
    """Only pair a path with its own handler, with the whole registration in view."""
    _, _, start, end, body = hit
    lines = body.split("\n")
    for part in parts or ():
        for binding in part.get("Bindings", ()):
            a, b = binding["Start"], binding["End"]
            if not start <= a <= b <= end:
                continue
            path, handler = binding["Path"], binding["Handler"]
            text = "\n".join(lines[a-start:b-start+1])
            if not path.isprintable() or path not in text or handler not in text:
                continue
            method = binding["Method"].upper()
            label = method + " " + path if method in ("GET", "POST", "PUT", "PATCH", "DELETE") else path
            yield a, b, label, handler, path


def candidate_path(links, question=""):
    """One bounded path of same-repository name matches. Do not join event peers."""
    best, score = [], 0

    def extend(node, path, visited, weight):
        nonlocal best, score
        if weight > score:
            best, score = path, weight
        if len(path) == 4:
            return
        for target, item in links.get(node, [])[:6]:
            if target not in visited:
                bonus = 6 if item["label"] == "argument" else 0
                if item["left"].startswith(("POST ", "PUT ", "PATCH ")):
                    bonus += 2
                if item["right"].lower() in question.lower() or item["left"].split()[-1].lower() in question.lower():
                    bonus += 8
                extend(target, path + [item], visited | {target}, weight + bonus + 1)

    for node in links:
        extend(node, [], {node}, 0)
    return best


def build(hits, parsed, question=""):
    contracts, definitions = defaultdict(list), defaultdict(list)
    components, code, calls, files = [], [], [], {}
    routed = set()
    operations = evidence.OPERATIONS.search(question)
    for i, hit in enumerate(hits, 1):
        repo, path, _, _, body = hit
        if evidence.is_test(path) or evidence.support_file(path, question):
            continue
        files.setdefault((repo, path), i)
        names = (evidence.GO_FUNC if path.endswith(".go") else evidence.DEF).findall(body)
        for name in names[:8]:
            definitions[repo, name].append(i)
        steps = []
        parts = parsed.get((repo, path))
        registered = list(bindings(hit, parts))
        for a, _, label, handler, route in registered:
            # Keep the span for suppressing raw argument facts even for a hidden probe.
            if evidence.PROBE.search(route) and not operations:
                continue
            routed.add((repo, route))
            calls.append((i, label, "argument", handler.rsplit(".", 1)[-1]))
            steps.append(edge(label, "argument", handler, [i], line=a))
        for caller, kind, term, line, possible in visible_facts(hit, parts):
            if not operations and (evidence.PROBE.search(term) or
                    re.search(r"(?:^|\.)(?:log(?:ger)?|Infof?|Debugf?|Warnf?|Errorf?|Fatalf?)\b", term, re.I)):
                continue
            if kind in ("invoke", "argument") and any(a <= line <= b for a, b, *_ in registered):
                continue
            if kind in BOUNDARIES:
                contracts[kind, term].append((repo, i, line, possible))
                if kind == "serves" and (repo, term) in routed:
                    continue
            elif kind in ("invoke", "argument") and caller != path:
                calls.append((i, caller, kind, term.rsplit(".", 1)[-1]))
            if kind == "invoke" and term in ("len", "make", "append", "string", "int", "new"):
                continue
            label = BOUNDARIES.get(kind) or ACTIONS[kind]
            steps.append(edge(caller, label, term, [i], possible=possible, line=line))
        steps.sort(key=lambda item: item["line"])
        if not steps and names:
            steps.append(edge(path, "declares", names[0], [i], possible=not parsed.get((repo, path))))
        code.append(steps)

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
    seen, routes = set(), defaultdict(int)
    all_routes = re.search(r"\b(?:list|all|every)\s+(?:the\s+)?(?:routes|endpoints|apis)\b", question, re.I)
    for (kind, term), entries in contracts.items():
        for repo, i, line, possible in entries:
            if (repo, kind, term) in seen or any(term == t and repo in (a, b) for a, t, b in paired):
                continue
            if kind == "serves":
                if not all_routes and routes[repo] >= 2 and term.lower() not in question.lower():
                    continue
                routes[repo] += 1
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
    trail = candidate_path(links, question)
    order = list(dict.fromkeys(i for item in trail for i in item["sources"]))
    # Preserve the selected registration or call even when it follows many other routes.
    selected = {(item["sources"][0], item["left"], item["right"]) for item in trail}
    rows = []
    for steps in code:
        if len(steps) > 5:
            keep = {0, 1, 2, len(steps)-1}
            chosen = next((j for j, item in enumerate(steps) if
                           (item["sources"][0], item["left"], item["right"].rsplit(".", 1)[-1]) in selected), 3)
            keep.add(3 if chosen in keep else chosen)
            steps = [steps[j] for j in sorted(keep)]
        rows.extend(steps)
    rows.sort(key=lambda item: order.index(item["sources"][0]) if item["sources"][0] in order else len(order))
    return {"system": components[:10], "code": rows[:24], "path": trail}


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
