# RepoMind Local 0.3

Ask a question across several local Git checkouts. Inspect source excerpts with file and line references before trusting the answer. Designed for macOS, with Linux support. No Python packages, Go modules, Docker, hosted LLM API or background sync required.

## Offline quick start

With Git, Python 3.12+ with SQLite FTS5 and Go installed, run these commands in the project root.

~~~sh
./setup.sh
./demo.sh
~~~

The default demo is offline. No model installation or account is required. See the [development guide](docs/DEVELOPMENT.md), [security boundaries](docs/SECURITY.md), [architecture](docs/ARCHITECTURE.md), [baseline audit](docs/BASELINE_AUDIT.md) and [roadmap](docs/ROADMAP.md).

## Office Mac with Ollama already installed

Use the approved project checkout, local server and models. Run these commands from the folder containing `rmind`. If Ollama is already running with the required settings, keep it running and skip terminal A.

**Terminal A** starts one foreground server. Leave it open and confirm the startup log shows `Ollama cloud disabled: true`.

~~~sh
./office-setup.sh --serve
~~~

**Terminal B** checks the listener. Confirm only the expected Ollama server is listening on 127.0.0.1:11434. Then run setup.

~~~sh
lsof -nP -iTCP:11434 -sTCP:LISTEN
./office-setup.sh
~~~

This builds and tests RepoMind, runs the offline demo, then uses disposable synthetic repositories for the full model demo. It does not download software, register work repositories or edit your private registry. Wait for `PASS: office setup complete` and review the cited answer. Confirm that DispatchBread sends bread.ready and Register listens. The excerpts do not establish retry behavior.

| Command | Purpose |
| --- | --- |
| `./office-setup.sh --check` | Check FTS5, local tags, embedding dimensions and a direct arithmetic chat request |
| `./office-setup.sh --models` | Repeat only the model demo including the checks |
| `./office-setup.sh --teach` | Ask the selected model to teach a service from scratch and check for cited prose without a diagram |
| `./office-setup.sh --architecture` | Test a three-service question with Gemma and an unrelated fourth repository |
| `./office-setup.sh --compare` | Ask both installed chat models about the same three services and compare prose coverage |
| `./office-setup.sh --offline` | Build, test and run only the offline demo |
| `./office-setup.sh --help` | Show all options |

Run `./office-setup.sh --architecture` after setup to check retrieval and answer formatting with the installed local model. This uses disposable fixtures only. Check that bakery, courier and receipts appear in the references and archive stays out. Look for two candidate events, `bread.ready` and `delivery.done`. The code never shows who supplies the delivery callback. A claim that the complete flow runs in production is unsupported. The coverage report counts services cited in the answer, events named, and separate sections for Concepts, Execution flow, Example and Limits. These checks measure coverage only. Read the answer to judge accuracy.

If embeddings work but chat fails, run `./office-setup.sh --check` and check the specific error. Chat requests use [Ollama's thinking control](https://docs.ollama.com/capabilities/thinking) to request final text directly. RepoMind rejects truncated output, thinking without an answer, unexpected tool requests and mismatched model tags. Verify the approved server version and exact local tags before trying again. Never paste model internals or company source into an issue.

### Recover a missing chat model

If the old tab shows `Missing or nonlocal model` and zero answer time, retrieval may have worked while generation never started. Stop RepoMind with Ctrl+C, leave the approved local Ollama server running and check its inventory. From the updated checkout, use the following if `gemma4:12b` and `embeddinggemma-2:270m` are available locally.

~~~sh
OLLAMA_HOST=127.0.0.1:11434 ollama list
./setup.sh
export REPOMIND_CHAT_MODEL=gemma4:12b
./office-setup.sh --teach
~~~

This test checks the exact selected tag, embeddings and chat, then uses a disposable bakery example. It requires cited Purpose, Concepts and Example sections, at least 80 cited words including 20 in Concepts, and no map. Read the output to judge whether the explanation distinguishes registering a handler from processing a request and sending an event from receiving it. The test measures coverage and cannot establish accuracy. It leaves your registered repositories and index untouched.

When the check passes, run `./rmind chat` from the same terminal. Browser chat checks the model inventory before opening. If the requested 26B tag is unavailable locally and an eligible local 12B is present, chat switches to 12B and tells you in the terminal and the tab. A missing embedding model or no usable chat model stops startup. The CLI `ask`, `doctor` and setup checks require the selected tag. To check 26B specifically, run `REPOMIND_CHAT_MODEL=gemma4:26b ./office-setup.sh --check`. No model is downloaded automatically.

## Chat with your repositories

Use the same private `REPOMIND_HOME` you used for registration and sync. For an existing hybrid index, start the approved local Ollama server if needed and run the following in the RepoMind checkout.

~~~sh
./rmind status
./rmind chat
~~~

If status reports that sync is required or your sources have changed, run `./rmind sync` first. The chat update works with the existing index format. See [Register repositories](#register-repositories) for initial setup.

Chat opens a local browser tab. To open it beside your editor, run `./rmind chat --no-open` and paste the full private URL into a trusted local browser pane. The tab removes the token from the address bar. After a reload, reopen the full link from the terminal. Keep the terminal open. Press Ctrl+C there to stop the server. The URL grants access to your indexed code while the server runs. Keep it private and disable browser sync and untrusted extensions.

Select a repository in the upper right for a focused walkthrough. Choose **All repositories** and name a route, event or symbol for cross-service questions. With **All repositories** selected, name one to six registered aliases in a flow or architecture question to limit retrieval. For a single generic alias in other questions, say “the bakery service” or use the picker. Naming a different service drops earlier unrelated discussion. The answer shows the detected scope. Short follow-ups can inherit that selection from the last three questions. Start a new chat to search broadly again. Changing scope starts a new conversation. Enter sends a question, Shift+Enter adds a line, and Cmd/Ctrl+K starts a fresh chat. Click a numbered citation to open the corresponding source lines. The tab retains up to 20 chats with 30 turns each until reload or close. Follow-ups use up to three recent turns.

| Style | Example question |
| --- | --- |
| Auto | What problem does this service solve and where should I start reading? |
| Teach me | Explain publish/subscribe from first principles. How does this project use it? Show one example. |
| Architecture | Trace `bread.ready` across services. Which links are inferred and which are explicit? |
| Deep dive | Walk through `DispatchBread` with one input. Which values change and what is returned? |
| Debug | If delivery fails here, where could the error go? Which checks could distinguish the causes? |

Replace demo identifiers with terms in your own repositories. You can switch styles for follow-ups. For example, after a high-level overview, ask “What happens to that input on the error path?” For a different topic start a new chat. To see only matching code without inference, use `./rmind --lexical chat` after a lexical sync. The terminal also accepts `./rmind ask 'Explain DispatchBread' --style learn` with styles `auto`, `learn`, `architecture`, `deep` and `debug`.

### Learn a service from scratch

Select the repository in a new chat and click **Teach me a service from scratch**. RepoMind fills in the selected name and chooses **Detailed**. Edit the question if you like, then press Enter. If you prefer to write your own, try “Teach me this service from scratch. Who needs it and why? Explain the key concepts, startup and external dependencies. Walk through one realistic request including validation, state changes and failures. Separate confirmed behavior from assumptions.”

The first part covers purpose, concepts, components and startup. While you read it, a second local request covers processing, data, an example, failures and missing evidence. You can use **Deep dive** for this too. “Only theory” asks for plain-language reasoning and a conceptual example. If the question also asks for startup or failure handling, those topics stay in the lesson. A partial lesson lists missing core sections.

### Diagrams and walkthroughs

Ask “Explain the end-to-end flow of the bakery service. Show high-level and implementation diagrams. Trace one order through the code, including an error.” Use your registered alias. **Teach me** and **Architecture** both support diagrams. Select **Detailed** for the full walkthrough.

**Diagrams · Auto** draws a map when you ask for one. **Text only** disables it, and **Include diagrams** requests a map alongside the explanation. “No diagrams” and “only theory” override an earlier diagram request in the same question, even with **Include diagrams** selected. The CLI equivalents are `--diagrams auto`, `--diagrams off` and `--diagrams on`.

* **High level** shows service boundaries, matching contracts and, when available, one candidate path inside a service. Dashed arrows mark inferred links. Passing a callback and calling it are different steps. Independent matches do not establish a single working pipeline.
* **Implementation** groups calls, conditions and returns by excerpt. Go receives the most detail. Text patterns and file membership provide limited information for other languages. Click a numbered reference to open the source. Where a line is known its number is highlighted.
* The browser makes verified excerpts available while it writes. Checked paragraphs appear above the map. If there is no usable answer, the browser shows the failure and keeps the sources available for inspection. The map samples selected ranges and can miss indirect calls and runtime configuration. Check important claims against the files.

After a lexical sync, `./rmind --lexical chat` can draw the same kinds of source maps with no model calls. Search results may differ between the two indexes. The regular `ask` command prints requested diagrams after the generated answer.

### Compare 12B and 26B locally

Gemma 4 12B remains the default. To evaluate [Gemma 4 26B](https://ollama.com/library/gemma4:26b), first have the exact model approved and available on the local server. RepoMind never downloads models. Both sizes use the same embedding index. The larger model can put more pressure on memory. Check Activity Monitor during the trial and close other memory-intensive applications if needed.

~~~sh
./office-setup.sh --compare
./rmind ask 'Explain how bakery and courier interact. Show diagrams and trace an order.' --compare --style architecture
REPOMIND_CHAT_MODEL=gemma4:26b ./rmind chat
~~~

The first command creates disposable repositories. Replace the aliases in the second command with two approved repositories in your own index. The comparison checks for both models, searches once and gives both the same excerpts sequentially. Each answer may need its own repair. Diagnostics include model name, time, omissions and missing sections. The synthetic report counts only the model prose. To use the default again, stop chat and start `REPOMIND_CHAT_MODEL=gemma4:12b ./rmind chat`.

Judge each model on a service overview, a cross-service trace and a failure case you already understand. Verify the purpose, entry point, data changes, failure handling, and gaps against the cited code. Reject an answer that invents handoffs or guarantees. Prefer the model that gets more of these checks right within your time and memory budget.

### Depth and timing

**Detailed** is the default. For a broad question, start with Architecture. Follow up in Deep dive with “Take one concrete input through this handler. Show where the payload is defined, which branch rejects it, and what the caller sees.” Detailed searches for related Go declarations and continuations of long functions. It can make a second local request to fill missing sections, revisit rejected paragraphs or cover uncited repositories. Validated paragraphs survive a failed follow-up request.

**Quick** requests a concise answer. For recognized exact identifiers such as `DispatchBread`, it can skip the embedding call and vector scan. Other questions still use hybrid search. Use Detailed when a lookup needs broader context. Either mode may take two passes if the entire first answer fails validation.

Open the timing row below a response to see search time, answer time, passes, validation reasons and missing sections. If available, it also shows model loading time and generation rate. A remaining warning means a paragraph could not be supported or a second pass failed. Click the citations and check the source. The terminal equivalents are below.

~~~sh
./rmind ask 'Explain DispatchBread with one input' --style deep --quality detailed --stats
./rmind ask 'Where is DispatchBread called?' --quality quick --stats
~~~

The model needs relevant indexed examples to explain a concept. If the first response fails all paragraph checks, RepoMind tries once more. Detailed walkthroughs request sections tied to specific sources. Other answers can retry with one field per excerpt. This can take longer. If both attempts fail, chat shows the failure category and a static source guide with clickable references. The guide can identify matching event strings but cannot prove message delivery. If the answer is partial or the local model cannot produce a supported paragraph, inspect the excerpts and try a specific repository and symbol. A citation identifies evidence to check. It cannot establish the interpretation or live behavior.

## Explore an index

After registering roots, run sync for each mode you use. Existing PR 01 databases upgrade on open and need a new sync. The following examples use the names from the temporary demo. Replace them with terms in your own authorized index. The demo deletes its temporary state on exit.

~~~sh
./rmind --lexical sync
./rmind --lexical verify
./rmind --lexical overview
./rmind --lexical graph 'bread.ready'
./rmind --lexical investigate 'DispatchBread' --hops 3
./rmind --lexical bench 'DispatchBread' --repeat 5
~~~

Use `--repo ALIAS` to scope overview, graph, investigation or retrieval. Graph shows exact term roles. Investigation follows candidate links for up to four steps. Overview summarizes directories and samples cross-repository links. Confirm them against the displayed source ranges.

Use `sync --full` to rehash all eligible files or `sync --rebuild` to replace the selected index transactionally. For optional foreground automation, `./rmind --lexical sync --runs 3 --interval 60` runs three times with a minute between completed runs. It stops on errors or Ctrl-C. Run `python3 -E -s -B benchmark.py` for a separate synthetic workload.

## 1. Prepare a personal Mac

Use a fresh directory outside any Git repo. Review the scripts first. Dependencies are Git, Python 3.12+ with SQLite FTS5, Go 1.22+ for the analyzer and fast scorer, and optionally Ollama for semantic search and answers. GitHub CLI is only needed to publish. If Homebrew is already installed, the following installs tools and downloads software over the internet. Skip existing tools as appropriate.

~~~sh
brew install python@3.12 go gh ollama
chmod +x rmind setup.sh demo.sh publish.sh
./setup.sh
./demo.sh
~~~

The launchers try python3 and versioned interpreters automatically. To override discovery, set PYTHON to one Python 3.12+ executable. If Git is missing on macOS, install the Command Line Tools with `xcode-select --install` and finish the installer first.

Setup compiles only the included Go code into .build, runs Go and Python tests, and checks FTS5. The demo creates temporary tracked files in two disposable Git repos, indexes them twice, asserts that DispatchBread finds the courier via bread.ready and removes the demo files on exit. Look for **PASS: found both repositories** and zero changes on the second sync. The demo never touches your real registry. Use `./setup.sh --python-only` to try the line-based fallback without building Go. A previously built engine is still used if present.

## 2. Test real models on the personal Mac

If Ollama is already running, quit the existing server before starting this one. Do not run two installations. In terminal A run the following and keep it open.

~~~sh
OLLAMA_NO_CLOUD=1 OLLAMA_HOST=127.0.0.1:11434 OLLAMA_MAX_LOADED_MODELS=1 OLLAMA_NUM_PARALLEL=1 ollama serve
~~~

Check server logs for “Ollama cloud disabled: true” and verify the listener is loopback only. This setting applies to that server process. Restart with the same settings next time. In terminal B, from the project folder, download the models once and test with synthetic data.

~~~sh
export OLLAMA_HOST=127.0.0.1:11434
lsof -nP -iTCP:11434 -sTCP:LISTEN
ollama pull embeddinggemma-2:270m
ollama pull gemma4:12b
ollama list
./demo.sh --models
~~~

Expect a nonempty answer to a tiny arithmetic check, an embedding dimension, two referenced files, and a cited answer about publishing and listening. Review the answer. The demo shows no retries or deployed broker. The two matching literals suggest a connection. The model may still make mistakes. If a citation check fails, inspect the excerpts. A machine with limited free memory can start with just the offline demo. Context is set to 16,384 tokens. Expect model swapping with one loaded model. Measure before scaling.

Ollama references are [local-only mode](https://docs.ollama.com/faq), [chat model](https://ollama.com/library/gemma4:12b) and [embedding model](https://ollama.com/library/embeddinggemma-2:270m). No API key is used. RepoMind sends HTTP requests only to the fixed IPv4 loopback address and rejects non-200 replies. Verify the local service and its settings independently. A local endpoint alone cannot establish what the server does with its input.

## 3. Optional one-time public release from a personal device

Only publish generic, personally owned files. Read every file listed by preview. This script is for the first release only and refuses existing repositories. Use your personal GitHub account. Do not paste login codes or tokens into chat. Make sure Git is configured to authenticate to GitHub with that account.

~~~sh
./publish.sh --preview
gh auth status --hostname github.com
# If needed, sign in interactively
gh auth login --hostname github.com --web --git-protocol https
gh auth setup-git --hostname github.com
gh api user --jq .login
./publish.sh
~~~

The script displays the destination, asks for the exact owner/repo, initializes Git with a local GitHub noreply author, stages only listed paths, commits and runs gh repo create with --public and --push. The repository name is repomind-local. Record the printed revision. If publishing fails after the local commit, inspect `git status`, `git remote -v` and GitHub before retrying. If the correct origin exists and the remote is empty, use `git push -u origin main`. Never force push or delete existing history to retry.

For a separate offline source package, after reviewing the commit run the following on the personal device.

~~~sh
git archive --format=zip --prefix=repomind-local/ -o ../repomind-source.zip HEAD
shasum -a 256 ../repomind-source.zip
git rev-parse HEAD
~~~

## 4. Managed device handoff

Follow the organization's software intake rules and approved channel for external code. Have the tool, exact models, local inference service, storage and source scope approved before installation or indexing. If internet sync is restricted, submit the reviewed source archive and checksum for an approved internal mirror or distribution. Never transfer company content through a personal account, cloud folder or removable drive. Only the generic source travels to the managed machine. Do not sign into personal AI or GitHub accounts there.

For an approved internal Git mirror, replace both values with the approved URL and the reviewed full commit ID. Skip this block for archive delivery. Compare the archive checksum against the independently supplied checksum before extraction.

~~~sh
MIRROR_URL='REPLACE_WITH_APPROVED_MIRROR'
REV='REPLACE_WITH_REVIEWED_COMMIT'
git clone --no-checkout "$MIRROR_URL" repomind-local
cd repomind-local
git checkout --detach "$REV"
test "$(git rev-parse HEAD)" = "$REV" && echo 'Revision verified'
~~~

Stop on any mismatch. Obtain runtimes and model files through approved software distribution. Never use public package installs or model pulls where restricted. If standalone inference is prohibited, do not use the model commands. This version does not implement a managed inference gateway. With approval, run setup and the synthetic demo first. Run the model demo only when the local server and both models have been cleared and configured.

## 5. Use two authorized repositories first

### Register repositories

Choose an approved unsynced private folder for state. The default is ~/.repomind-local. Use an absolute physical path outside all Git checkouts and the tool. The state directory must be owned by you with mode 0700. Registry, SQLite and sidecar files require mode 0600. Avoid symlinks and traversal components. Use distinct physical Git roots separate from the application. Use the same REPOMIND_HOME in every shell. Replace the two example paths with exact Git roots.

~~~sh
export REPOMIND_HOME="$HOME/.repomind-local"
./rmind add-repo service-a "$HOME/work/service-a"
./rmind add-repo service-b "$HOME/work/service-b"
./rmind --lexical sync
./rmind --lexical status
./rmind --lexical context 'SomeKnownFunction' --repo service-a
~~~

The --lexical option uses a separate database without contacting Ollama. For the full hybrid pipeline after the real model demo passes, use the following.

~~~sh
./rmind sync
./rmind status
./rmind map
./rmind context 'SomeKnownFunction' --hops 2
./rmind ask 'Where is SomeKnownFunction called and what happens on error?' --hops 2
./rmind bench 'SomeKnownFunction'
~~~

Repeat sync after local changes. It never fetches, pulls, edits code, or executes indexed code. The tool reads tracked working-tree files including uncommitted changes. It skips untracked files, symlinks, hidden paths, common dependency directories, several credential patterns, files over 250 KB, binary text and lines over 3,000 characters. The extension allowlist is in repomind.py. Review it before adding repos. Detection is incomplete. Avoid sensitive questions in shell history. Check local output, backups, retention rules and terminal logs.

To stop indexing a repo, remove its alias from the private repos.json when no command is running and sync each previously used index. For the last repo, retire the state directory according to retention policy. Source excerpts, paths, vectors, metadata, SQLite journals and backups can persist in plaintext. Deleting a row does not securely erase it. Keep this data off Git and personal services. Search requires a sync after registry changes.

## Retrieval and evaluation

- Sync checks file metadata and rehashes changed candidates. Use --full if timestamps are unreliable. It replaces only changed files and removes missing entries in a transaction. A failed sync rolls back. Changing the embedding digest requires sync --rebuild or fresh state. After upgrading from v0.2 start with a new directory. Never copy old indexes into this checkout.
- Go declarations produce symbols, syntactic calls and literals. Invalid Go and other languages fall back to line chunks. The map groups paths and symbols by repository. Links are candidate matches on short names and shared literals. They do not resolve types, deployment config, routing or runtime traces.
- Hybrid retrieval combines FTS5 BM25 with cosine rankings and follows candidate links. Chat uses up to three hops. Each file contributes at most two excerpts, or four for overviews and diagrams. The Go scorer streams all vectors and keeps 64 candidates. Search remains linear in vector count. It uses bounded memory for scoring. No accuracy or latency guarantee is implied.
- Ask and chat check current source ranges, paragraph citations, lexical overlap and backtick quotations. Always open the referenced lines to verify a claim. The model has no shell tools. There is no autonomous agent, persistent conversation memory or scheduled job.
- Before expanding, test ten known questions including missing features, errors and cross-repo paths. Compare top five hits with source truth. Track first and second sync durations, warm retrieval time with bench, model answer time and memory pressure. Add repos in small batches only after the results are useful.
