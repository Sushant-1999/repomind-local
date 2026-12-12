#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
umask 077
work=$(mktemp -d "${TMPDIR:-/tmp}/rmind.XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT
export REPOMIND_HOME="$work/state"
# Keep inherited repository overrides and user filters out of the fixtures.
for key in ${!GIT_@}; do unset "$key"; done
export GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1 GIT_ALLOW_PROTOCOL=''
flags=(--lexical)
if [[ "${1:-}" == --models ]]; then flags=(); ./rmind doctor; fi
for service in bakery courier; do
  git init -q --template= "$work/$service"
done
cat >"$work/bakery/publish.go" <<'EOF'
package bakery

type Bus interface { Send(string, string) error }

func DispatchBread(bus Bus, order string) error {
    return bus.Send("bread.ready", order)
}
EOF
cat >"$work/courier/receive.go" <<'EOF'
package courier

type Router interface { Listen(string, func(string) error) }

func Register(r Router, deliver func(string) error) {
    r.Listen("bread.ready", deliver)
}
EOF
for service in bakery courier; do
  git -C "$work/$service" -c core.hooksPath=/dev/null add -- '*.go'
  ./rmind add-repo "$service" "$work/$service"
done
run_demo() {
  if [[ ${#flags[@]} -eq 0 ]]; then ./rmind "$@"; else ./rmind --lexical "$@"; fi
}
run_demo sync
run_demo sync >"$work/second"
cat "$work/second"
grep -Fq 'bakery: 0 changed, 1 unchanged' "$work/second"
grep -Fq 'courier: 0 changed, 1 unchanged' "$work/second"
run_demo verify
run_demo status
run_demo overview
run_demo graph 'bread.ready' >"$work/graph"
cat "$work/graph"
grep -Fq 'produces  bread.ready' "$work/graph"
grep -Fq 'consumes  bread.ready' "$work/graph"
run_demo investigate 'DispatchBread' --hops 2 >"$work/trace"
grep -Fq 'Step 1' "$work/trace"
run_demo bench 'DispatchBread' --repeat 3
run_demo context 'DispatchBread' --hops 2 >"$work/result"
cat "$work/result"
grep -Fq 'bakery/publish.go:' "$work/result"
grep -Fq 'courier/receive.go:' "$work/result"
echo 'PASS: found both repositories.'
if [[ "${1:-}" == --models ]]; then
  echo 'Checking the final cited answer...'
  ./rmind ask 'Trace bread.ready in two short lines. Name the sending function and the listener registration function. Cite each line. Mention whether either excerpt shows retries.' --hops 2
  echo 'PASS: model demo completed with a cited answer.'
fi
