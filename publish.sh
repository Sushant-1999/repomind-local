#!/bin/bash
# Initial publication only. Never use this script on a managed work machine.
set -euo pipefail
cd "$(dirname "$0")"
files=(.gitignore README.md rmind setup.sh office-setup.sh demo.sh publish.sh repomind.py localmodel.py engine/main.go engine/main_test.go tests/test_local.py
       answers.py flow.py chat_server.py web/index.html web/chat.css web/chat.js tests/test_chat.py
       AGENTS.md python.sh safety.py evidence.py benchmark.py tests/test_foundation.py tests/test_model.py tests/test_pipeline.py docs/ARCHITECTURE.md
       docs/BASELINE_AUDIT.md docs/DEVELOPMENT.md docs/ROADMAP.md docs/SECURITY.md)
if [[ -n "$(git rev-parse --show-toplevel 2>/dev/null || true)" || -e .git ]]; then
  echo "Run once in a fresh extracted directory outside any Git repository." >&2
  exit 1
fi
for f in "${files[@]}"; do
  [[ -f "$f" && ! -L "$f" ]] || { echo "Missing file or symlink: $f"; exit 1; }
done
[[ ! -L engine && ! -L tests && ! -L docs && ! -L web ]] || exit 1
if [[ "${1:-}" == "--preview" ]]; then
  printf '%s\n' "${files[@]}"
  exit 0
fi
export GH_HOST=github.com
user=$(gh api --hostname github.com user --jq .login)
uid=$(gh api --hostname github.com user --jq .id)
[[ "$user" =~ ^[a-zA-Z0-9-]+$ && "$uid" =~ ^[0-9]+$ ]] || exit 1
repo="$user/repomind-local"
echo "Public destination: https://github.com/$repo"
printf '%s\n' "${files[@]}"
read -r -p "Review these files. Type $repo to create the public repo and push: " confirm
[[ "$confirm" == "$repo" ]] || { echo 'Cancelled.'; exit 1; }
git init -b main
git config --local user.name "$user"
git config --local user.email "$uid+$user@users.noreply.github.com"
git add -- "${files[@]}"
git diff --cached --check
git diff --cached --stat
git commit -m "Add local multi-repository search and synthetic demo"
gh repo create "$repo" --public --source=. --remote=origin --push
echo "Published https://github.com/$repo"
echo "Revision $(git rev-parse HEAD)"
