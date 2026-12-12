"""Reproducible lexical workload using two temporary Git checkouts."""
import argparse
from contextlib import closing, redirect_stdout
import io
import os
from pathlib import Path
import statistics
import tempfile
import time

import repomind as rm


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
    parser.add_argument("--files-per-repo", type=int, default=1000)
    args = parser.parse_args()
    if not 1 <= args.files_per_repo <= 10000:
        parser.error("Choose 1–10000 files per repository")
    with tempfile.TemporaryDirectory() as temp:
        run(Path(temp).resolve(), args.files_per_repo)
