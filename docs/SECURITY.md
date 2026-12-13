# Security and privacy

## Trust boundary

Use a trusted local account, application checkout, toolchain, PATH, Python interpreter and private storage with trusted parent directories. Use only authorized local Git checkouts with trustworthy Git metadata. Treat source text and model output as untrusted input. RepoMind does not isolate a hostile same-user process, filesystem, compromised Git installation or malicious local inference server.

- Runtime Git commands use explicit arguments, a reduced environment, no stdin, no optional locks, disabled hooks and filesystem monitor, disabled transport protocols and a 60-second timeout. Only root discovery and tracked-file listing run against sources. No checkout, fetch, pull, filters for content conversion, builds or source execution are required.
- Use physical Git roots separate from state and the application. Direct paths cannot include traversal, control characters or symlink components. On macOS the system aliases /tmp and /var map to their /private locations. Linked worktrees can use a regular .git file.
- Source reads walk child components relative to directory descriptors with no-follow flags. Only single-link regular files are eligible. Hidden paths, common dependency/build folders, suspicious filenames, binary or invalid UTF-8 data, files over 250,000 bytes and lines over 3,000 characters are skipped.
- Filename and content checks cover common credentials, private keys, provider tokens and embedded passwords. They can miss secrets and exclude legitimate code. Review the source scope before indexing. The application does not guarantee secret removal.
- Lexical mode never calls Ollama. Hybrid requests use 127.0.0.1 port 11434. Verify the service, local model identity, offline settings and access controls independently. A loopback listener could forward inputs. Never use an unapproved server.

## Private state

Set REPOMIND_HOME to an absolute path on unsynced local storage outside Git checkouts. The default is ~/.repomind-local. The current user must own the directory (0700) and each registry, database and existing SQLite sidecar (0600). Symlinks, hard-linked files and unexpected file types are refused. The CLI uses umask 077. Existing unsafe objects are rejected without changing permissions or deleting data.

If validation fails, stop writers, verify ownership, inspect links and permissions locally, then correct only known private items or choose a new directory. Never apply recursive permission changes to a checkout or shared folder. Avoid concurrent registry edits. Replacement is atomic but writers can overwrite one another.

Indexes, journals, backups and vectors contain sensitive plaintext or derived information. Removing a registry entry alone leaves both indexes intact. Sync each previously used index after removal. For the last entry, retire the state directory under the applicable retention policy. Previously indexed sensitive data may persist in free pages or backups. Use encrypted storage and follow local retention requirements.

## Output and incident handling

CLI errors avoid raw exceptions, Git stderr, argument values and model payloads. Progress includes validated aliases. Explicit results can contain paths, snippets and sensitive answers. Protect terminal scrollback, histories, process arguments, logs and screenshots. Use synthetic examples for reports. If a secret is indexed, stop querying, secure the state and backups, follow incident procedures and rebuild from reviewed inputs.

The one-time publish.sh script is a separate, network-capable release tool. It is never part of setup, indexing or offline verification. Do not run it on a managed device or against private data.

## Index and model safeguards

- Git path output is spooled in a temporary private file in the state directory. Sync trusts local metadata on its fast path. Rehash with `sync --full` after restores or on filesystems with coarse timestamps. After changing filters or analyzer versions run sync for each used index.
- Queries require a registry fingerprint matching the last successful sync. This protects against stale alias mappings. Indexed results may still be stale after ordinary worktree edits. Ask rereads selected ranges before sending them to local chat.
- The Ollama client permits only tags, embed and chat. It uses a five-second connect timeout and socket timeouts of 10, 180 and 600 seconds respectively. It checks elapsed time between reads. These are not hard process deadlines. Response bodies are capped at 2 MiB, 8 MiB and 512 KiB respectively. JSON and model output are untrusted. There is no redirect, remote fallback or automatic transport retry. Only gemma4:12b and gemma4:26b are accepted for chat. Only browser chat can step down from an unavailable 26B tag to an independently checked local 12B tag. This selection never bypasses the embedding check, a failed connection or a malformed inventory. The browser cannot select a model through request data. The optional comparison sends the same selected evidence to each installed local tag sequentially. For each model, up to one additional local generation uses the original request and excerpts to finish a Detailed onboarding lesson, revisit missing coverage or repair a rejected answer. Rejected text is never included in that request or the diagnostics. Ctrl-C closes the connection. The server controls actual cancellation and model unloading.
- Ask and chat request immediate release of the query embedding. The first generation asks the local service to keep the model loaded for up to 60 seconds for reuse. A second pass requests immediate release. Per-request timings and validation counts are returned in memory. They exclude source text and generated prose. Sync requests a short two-minute embedding keep-alive. Configure the approved local server for one loaded model and one parallel request. Client settings alone cannot enforce server behavior.
- Foreground repeat sync is opt-in and stops after the requested number of runs, on failure, on registry change or on interruption. No scheduled system job is created.

## Browser chat

Chat binds to 127.0.0.1 on a temporary port by default. The three static assets are public on that listener. Access to repository aliases, questions and answers requires the expected host and origin and a random per-launch token in a request header. The private URL carries the token in its fragment. The chat removes that fragment from the address bar after reading it. Reopen the terminal link after a reload. Anyone with the URL and local access may be able to query your index. Never forward the port or share the link. Stop the server with Ctrl+C when done.

RepoMind keeps conversations in tab memory and sets no-store on responses. Model output and source are rendered as text. Diagram labels and links use local source data and fixed DOM elements. No model markup is executed. Streaming uses the same authenticated request, origin checks and single-request gate. The application has no remote scripts, file browser, unrestricted file-read endpoint or code execution feature. Use a trusted local browser profile with sync and untrusted extensions disabled. Browser history, crash reports, accessibility tools, screenshots, the clipboard and the local model service can retain data independently. Closing a tab does not stop the listener or cancel an active model request.
