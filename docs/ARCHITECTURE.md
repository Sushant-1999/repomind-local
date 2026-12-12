# Architecture after PR 01

RepoMind is a foreground CLI. There is no daemon, scheduler or external database. Each invocation uses one private registry and either the lexical or hybrid index.

## Current data flow

1. `rmind` discovers Python through `python.sh`. `repomind.py` parses commands. `safety.py` checks physical paths, ownership, file modes and Git roots. `add-repo` atomically replaces the alias-to-root JSON object. `doctor` can run without any state.
2. `sync` checks all registered Git roots before inference. Git lists tracked paths with NUL delimiters. Reads use the working tree, including uncommitted edits. File type, path, size, UTF-8, line length and credential filters run before indexing. Skipped or missing files drop out of the next successful sync.
3. One immediate SQLite transaction spans all repositories. The file identity combines a chunking version, analyzer mode and SHA-256. Changed files replace their chunks and edges. Unchanged files keep their rows. Removed aliases are pruned. The sync timestamp and embedding digest commit with the data. Failure or interruption before commit rolls back the transaction.
4. The optional Go process receives JSON source strings over stdin and returns declaration ranges, names, calls and string literals. It uses physical Go lines. Missing engine, invalid Go and other languages use line chunks. Chunks overlap within a region and carry 1-based inclusive line numbers.
5. Hybrid sync sends batches of up to 16 snippets to the fixed loopback embedding endpoint. It checks model identity and vector width. Lexical sync skips this step entirely.
6. Retrieval uses a read transaction. FTS5 BM25 and optional normalized vector dot products contribute reciprocal ranks. Go or Python streams vectors and keeps 64 candidates. Up to two hops follow shared literals and caller/name matches. Selection caps excerpts per file at two with an approximate 14,000-byte budget.
7. `context` displays excerpts. `bench` times retrieval. `ask` sends the question and selected excerpts to the local chat endpoint and checks citation number bounds. `status` and `map` read the local index. Displayed text has terminal control characters filtered.

## Storage

| Object | Purpose |
| --- | --- |
| repos.json | Shared private registry of physical checkout roots |
| lexical.db / hybrid.db | Independent SQLite databases, WAL mode, foreign keys enabled |
| meta / files | Model digest, width when present, last sync and per-file hashes |
| chunks / fts | Text, alias, path, ranges, symbol and optional float32 BLOB, plus FTS5 rows keyed by chunk ID |
| edges | Indexed terms for definitions, syntactic calls and literals |

Chunk deletion cascades to edges and triggers FTS deletion. Schema initialization precedes the sync transaction. A failed first run can leave an empty database. Registry updates are separate from index commits. After manual registry edits, sync each index before querying.

## Costs and boundaries

Source text is read one bounded file at a time. Each sync still reads and hashes all eligible content. Git output, the sorted path set and saved hashes scale with a repository's file count. Per-file chunks are collected in memory. Hybrid search scans all in-scope vectors. Long embedding runs hold a writer transaction. No large-repository performance claims have been validated.

The current maps and links are heuristics. Type resolution, durable contract graphs, migrations, hierarchical knowledge, investigation and claim verification are planned in [ROADMAP.md](ROADMAP.md).
