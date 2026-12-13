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
if [[ "${1:-}" == --models || "${1:-}" == --architecture || "${1:-}" == --teach ]]; then flags=(); ./rmind doctor; fi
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
if [[ "${1:-}" == --teach ]]; then
  cat >"$work/bakery/README.md" <<'EOF'
The bakery lets staff mark a baked order ready for pickup. It publishes the order
number on bread.ready so a courier can collect the bread while the baker starts
the next order. Registration alone cannot confirm actual delivery.
EOF
  cat >"$work/bakery/server.go" <<'EOF'
package bakery
func RegisterRoutes(r Router) {
    r.GET("/health", Health)
    r.POST("/orders/ready", MarkReady)
}
func MarkReady(bus Bus, order string) error {
    if order == "" { return ErrMissingOrder }
    return DispatchBread(bus, order)
}
EOF
  git -C "$work/bakery" -c core.hooksPath=/dev/null add -- README.md server.go
  ./rmind sync
  echo 'Checking an explanation of a synthetic bakery with the selected local model...'
  ./rmind ask 'Teach me the bakery service from scratch. Explain the business problem, why publishing helps, and how registration differs from processing. Include a realistic example order and explain what is unknown. Show a high-level diagram. Please give only theory dont give diagram.' \
    --repo bakery --style deep --quality detailed --stats >"$work/lesson" || {
      cat "$work/lesson"
      exit 1
    }
  cat "$work/lesson"
  . ./python.sh
  "$PYTHON" -E -s -B benchmark.py --review-lesson <"$work/lesson"
  exit 0
fi
if [[ "${1:-}" == --architecture || "${1:-}" == --compare ]]; then
  if [[ "$1" == --compare ]]; then set -- --compare; else set --; fi
  for service in receipts archive; do
    git init -q --template= "$work/$service"
  done
  cat >>"$work/courier/receive.go" <<'EOF'

func Deliver(bus Bus, order string) error {
    return bus.Send("delivery.done", order)
}
EOF
  cat >"$work/receipts/save.go" <<'EOF'
package receipts
func Register(r Router, save func(string) error) {
    r.Listen("delivery.done", save)
}
EOF
  cat >"$work/archive/copy.go" <<'EOF'
package archive
func Copy(r Router) { r.Listen("bread.ready", copyOrder) }
EOF
  for service in receipts archive; do
    git -C "$work/$service" -c core.hooksPath=/dev/null add -- '*.go'
    ./rmind add-repo "$service" "$work/$service"
  done
  ./rmind sync
  ./rmind ask 'Investigate how bakery, courier and receipts interact. Explain their responsibilities, contracts and dependencies. Trace one order. Separate evidence from assumptions.' --style architecture --top 12 --hops 2 --diagrams on --stats "$@" >"$work/answer" || {
    cat "$work/answer"
    exit 1
  }
  cat "$work/answer"
  for service in bakery courier receipts; do
    grep -Eq "^\\[[0-9]+\\] $service/" "$work/answer"
  done
  if grep -Eq '^\[[0-9]+\] archive/' "$work/answer"; then exit 1; fi
  echo 'Retrieval passed. Three requested repositories found and archive excluded.'
  . ./python.sh
  "$PYTHON" -E -s -B benchmark.py --review-architecture <"$work/answer"
  exit 0
fi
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
