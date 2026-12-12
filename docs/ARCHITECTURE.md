# RepoMind Local architecture

RepoMind is a foreground CLI. One invocation uses one private registry and either the lexical or hybrid index. The application requires no background service for lexical search.

## Sync

1. `rmind` discovers Python via `python.sh`. `repomind.py` parses commands. `safety.py` validates physical paths, ownership, modes and exact Git roots. Registration atomically replaces repos.json. Doctor works without state.
2. Git lists tracked names with NUL separators into a private temporary file under state. The reader consumes 64 KiB blocks, deduplicates adjacent entries and rejects unexpected order or truncation. Sync removes index paths in gaps between eligible Git paths using SQLite binary ordering. It never needs a repository-wide Python path set.
3. Sync checks single-link regular files with no-follow traversal. Matching device, inode, size, modification and change timestamps plus analyzer version permit a fast skip. Otherwise bounded working-tree reads, text and credential exclusions precede SHA-256 comparison. Use `--full` when metadata is unreliable. Uncommitted edits are eligible.
4. Go reads JSON strings from pipes. It extracts declaration ranges, receiver-qualified symbols, imports, selector and generic calls and literal arguments. Physical positions ignore Go line directives. Missing engine or invalid Go uses overlapping line chunks. Python also applies lightweight patterns to other text. All reported ranges are 1-based and inclusive.
5. Hybrid sync iterates batches of at most 16. A SHA-256 key covers model digest, alias, path and exact chunk text. Old chunks remain available during replacement for reuse. New vectors are normalized float32 BLOBs. Removing a chunk removes its cache entry. A rename or changed digest invalidates reuse. There is no independent vector archive.
6. A single immediate transaction covers all indexed repositories, changed chunks, pruned files, model identity, registry fingerprint and timestamp. Sync failure or interruption before commit rolls everything back. Rebuild clears the selected index inside the same transaction. Schema changes and registry edits are separate.

## Storage and recovery

| Object | Contents |
| --- | --- |
| repos.json | Shared private registry of aliases and roots |
| lexical.db / hybrid.db | Independent SQLite databases with WAL and foreign keys |
| meta / files | Model identity, vector width in bytes, registry fingerprint, sync timestamp, per-file hash and metadata stamp |
| chunks / fts | Text, alias, path, ranges, symbol, optional vector and searchable FTS5 rows |
| embedding_keys | Input digest referencing a live chunk with its vector |
| edges | Indexed associations between a chunk, role and term |

SQLite user_version 0 includes PR 01 and empty databases. Opening one migrates it transactionally to version 1. Unknown versions are refused. The next sync refreshes old chunks. Reads of search evidence require a matching registry fingerprint. Status can report an out-of-date registry. Verify runs quick, foreign key, text, vector width and FTS integrity checks. It does not check whether the working tree changed.

## Search and investigation

Exact symbol and contract matches supplement FTS5 BM25 and optional cosine ranks. The scorer streams vectors into a top-64 heap, using lower IDs first for ties. A read transaction gives consistent results. The optional repository restriction applies to candidates and expansion.

`evidence.py` connects complementary roles by indexed term. Examples include producer/consumer, request/handler, SQL write/read, environment setter/reader, module/import prefix and definition/call. A common string is weaker evidence. Go module matching considers up to 12 import path prefixes. The graph is computed from stored evidence without materializing all possible pairs. Overview groups by repository and top-level folder, with counts and sampled references. Map shows individual files.

Regular retrieval follows up to two hops. Investigation starts from up to three seeds, visits up to 24 terms and 12 neighbors per chunk, keeps up to eight next candidates per step and stops after at most four steps. It prints candidate links with both source ranges. This is static analysis. It cannot prove deployment, runtime delivery, type resolution or retry behavior.

Ranking favors named repositories and symbols, discounts likely tests unless the question asks about them, and boosts matching boundary roles even when both were already search results. Additional occurrences after three hits for one symbol wait behind other candidates unless the question requests a comparison. Architecture questions sample entry points, documentation and boundary roles in the selected repository or explicitly named aliases. For AI answers, two to six recognized aliases restrict exact, lexical, semantic and graph retrieval. RepoMind looks for complementary event, HTTP and SQL roles and interleaves ranked candidates by repository before compacting. A repository selected in the UI or CLI takes precedence. The latest question with aliases within the three-turn history can supply scope on follow-ups. Selection trims overlapping lines, limits each file to two excerpts and caps formatted evidence at 14,000 UTF-8 bytes for ordinary search and Quick, or 17,000 for Detailed. With graph traversal enabled, Detailed inspects three to six leading candidates for Go declarations in the same repository and overlapping continuation chunks. It uses the symbol index and keeps the original top candidates first. This is a heuristic and cannot resolve Go types. Quick can bypass query embedding and vector scoring for an exact camel-case, dotted or underscored definition outside a multi-alias question. It still runs keyword and graph retrieval on the hybrid database.

## Local chat

`rmind chat` serves the files in `web/` from a foreground loopback server. The browser sends the current question, scope, explanation style and up to three recent turns. Retrieval uses only questions and extracted topic names. Prior answers are untrusted conversational hints, limited to 600 UTF-8 bytes per turn for the model. Chat searches up to two hops, or three for Architecture and Deep dive, and returns up to 12 excerpts. Each query opens its own database connection and checks the registry fingerprint. The server admits one search at a time. The lexical mode returns only source excerpts.

Ask and chat check selected line ranges against the working tree and request embedding release before generation. `answers.py` asks the local model for structured sections, paragraphs and numeric excerpt IDs. It also accepts individually cited lines if the server ignores the response schema. Each retained paragraph needs valid references and a matching term from each cited location or excerpt. Backtick quotes must occur in the cited code or location. Invalid paragraphs are omitted with a warning. Matching duplicated inline references and JSON fences are normalized before validation. Exact quoted code can include array indices. Detailed selects an explanation outline by intent. If a section is missing, a paragraph failed or a requested repository has evidence but no citation, it can request one targeted supplement. That pass uses the same excerpts and does not see failed claims. It adds distinct paragraphs from the requested sections that pass the original checks. A replacement for an omitted paragraph must match its section and share a reference when valid IDs were available. Sections can still be missing. The timing panel shows coverage gaps. If a complete response yields zero usable paragraphs, one more request uses fixed fields corresponding to excerpt IDs. The same checks apply to the resulting notes. If neither answer works, chat provides a separate guide based on source locations and possible event matches from the displayed text. CLI ask still fails if no paragraph passes. These checks cannot prove the reasoning or detect all fabricated claims.

## Costs

Sync still enumerates tracked paths and stats eligible files. It uses private scratch space proportional to Git path bytes, one bounded source file and small input batches. WAL growth and writer duration depend on changed content and inference time. Hybrid retrieval remains linear in vector count. Overview and integrity checks may scan the index. The synthetic benchmark exercises small files and lexical retrieval only.
