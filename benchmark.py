"""Reproducible lexical workload using two temporary Git checkouts."""
import argparse
from contextlib import closing, redirect_stdout
import io
import os
from pathlib import Path
import re
import statistics
import sys
import tempfile
import time

import repomind as rm


def lesson_report(answer):
    """Smoke check for prose coverage on the disposable English bakery fixture."""
    refs = set(re.findall(r"^\[(\d+)\] bakery/.+:\d+-\d+$", answer, re.M))
    words = {}
    section = None
    for line in answer.splitlines():
        if line in ("Service map", "Implementation map", "Possible local path by name"):
            print("FAIL: a diagram appeared in the text-only lesson.")
            return False
        if line in rm.answers.SECTIONS:
            section = line
        elif section and re.search(r"\[\d+\]$", line):
            ids = set(re.findall(r"\[(\d+)\]", line))
            if ids and ids <= refs:
                words[section] = words.get(section, 0) + len(re.findall(r"\b[A-Za-z]+\b", line))
    print(f"Cited lesson · {sum(words.values())} words · {words.get('Concepts', 0)} in Concepts")
    missing = [s for s in ("Purpose", "Concepts", "Example") if not words.get(s)]
    if missing:
        print("FAIL: missing cited sections — " + ", ".join(missing))
        return False
    if words["Concepts"] < 20 or sum(words.values()) < 80:
        print("FAIL: expected at least 80 cited words, including 20 explaining concepts.")
        return False
    print("PASS: cited text-only lesson. Check the reasoning manually. No broker delivery is demonstrated.")
    return True


def architecture_report(answer):
    """Score observable features of the synthetic CLI answer, without grading its reasoning."""
    split = re.split(r"^=== (gemma4:(?:12b|26b)) ===$", answer, flags=re.M)
    if len(split) > 1:
        for tag, body in zip(split[1::2], split[2::2]):
            print(tag)
            architecture_report(split[0] + body)
        return
    refs = dict(re.findall(r"^\[(\d+)\] ([\w.-]+)/.+:\d+-\d+$", answer, re.M))
    prose = [line for line in answer.splitlines() if not line.startswith("  ") and re.search(r"\[\d+\]$", line)]
    cited = {refs.get(n) for line in prose for n in re.findall(r"\[(\d+)\]", line)}
    services = len(cited & {"bakery", "courier", "receipts"})
    events = sum(any(name in line for line in prose) for name in ("bread.ready", "delivery.done"))
    sections = sum(name in answer.splitlines() for name in ("Concepts", "Execution flow", "Example", "Limits"))
    print(f"Answer coverage · {services}/3 services cited · {events}/2 event names · "
          f"{sections}/4 teaching sections · {len(prose)} paragraphs")
    if services < 3 or events < 2 or sections < 4:
        print("Review missing coverage before judging the explanation.")
    print("Check accuracy manually. The example never wires Deliver to Register.")


def fixture(base, count):
    repos = {}
    for alias, verb in (("publisher", "Publish"), ("worker", "Subscribe")):
        root = base / alias
        rm.git(base, "init", "-q", "--template=", str(root))
        repos[alias] = str(root)
        folder = root / "internal" / "services" / "contracts"
        folder.mkdir(parents=True)
        for i in range(count):
            path = folder / f"handler_{i:06}.go"
            path.write_text(f'package contracts\nfunc {verb}{i}() {{ bus.{verb}("event.{i}", work) }}\n')
        rm.git(root, "add", "--", "internal")
    return repos


def run(base, count):
    repos = fixture(base, count)
    state = base / "state"
    print(f"Lexical / {2*count} files / {'Go' if rm.engine_available() else 'Python'}")
    with closing(rm.open_db(state, True)) as db:
        for stage in ("initial", "unchanged", "one edit"):
            if stage == "one edit":
                path = base / "worker/internal/services/contracts/handler_000000.go"
                with path.open("a") as stream:
                    stream.write("// changed\n")
            start = time.perf_counter()
            with redirect_stdout(io.StringIO()):
                rm.sync(db, repos, state, True)
            print(f"{stage} sync {(time.perf_counter()-start)*1000:.2f} ms")
            if db.execute("SELECT count(*) FROM files").fetchone()[0] != 2*count:
                raise RuntimeError("Incorrect indexed file count")
        rm.verify(db)
        times = []
        for i in range(21):
            start = time.perf_counter()
            hits = rm.retrieve(db, f"Publish{i % count}", True, top=5)
            times.append((time.perf_counter()-start)*1000)
            if {hit[0] for hit in hits} != set(repos):
                raise RuntimeError("Missing cross-repository evidence")
        print(f"20 warm queries, median {statistics.median(times[1:]):.3f} ms")


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--review-lesson", action="store_true", help="check the synthetic text-only lesson on stdin")
    parser.add_argument("--review-architecture", action="store_true", help="review synthetic demo output on stdin")
    parser.add_argument("--files-per-repo", type=int, default=1000)
    args = parser.parse_args()
    if args.review_lesson:
        sys.exit(0 if lesson_report(sys.stdin.read(64000)) else 1)
    if args.review_architecture:
        architecture_report(sys.stdin.read(64000))
        sys.exit(0)
    if not 1 <= args.files_per_repo <= 10000:
        parser.error("Choose 1–10000 files per repository")
    with tempfile.TemporaryDirectory() as temp:
        run(Path(temp).resolve(), args.files_per_repo)
