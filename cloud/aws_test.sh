#!/usr/bin/env bash
# Tests for cloud/aws.sh helpers that need no AWS account: machine access is replaced by stubs.
#   cloud/aws_test.sh
set -uo pipefail
cd "$(dirname "$0")/.." || exit 1
failures=0

# Load one function from aws.sh without running the script.
load() { eval "$(awk -v f="$1() {" 'index($0, f) == 1 {on = 1} on {print} on && /^}/ {exit}' cloud/aws.sh)"; }

check() {  # check NAME EXPECTED ACTUAL
  if [ "$2" = "$3" ]; then echo "ok   $1"; else echo "FAIL $1: expected [$2], got [$3]"; failures=$((failures + 1)); fi
}

# build_images scenario: the build on MACHINE (app|load) fails the first N times; prints what happened.
build_scenario() {
  local machine=$1 failures_wanted=$2
  # shellcheck disable=SC2329  # the stubs are called by build_images
  (
    die() { echo "die"; exit 1; }
    say() { :; }
    cmd_down() { echo "down"; }
    sleep() { :; }
    load build_images
    counter=$(mktemp); out=$(mktemp); echo 0 > "$counter"
    on() {  # builds run in background subshells, so count them in a file
      [ "$1" = "$machine" ] || return 0
      local n=$(( $(cat "$counter") + 1 )); echo "$n" > "$counter"; [ "$n" -gt "$failures_wanted" ]
    }
    # inner subshell with the script's own strict mode: die exits only the step
    (set -euo pipefail; build_images) > "$out" 2>&1
    echo "exit=$? $(tr '\n' ' ' < "$out")"
    rm -f "$out" "$counter"
  )
}

for machine in app load; do
  check "$machine: builds once when the first build works" "exit=0 " "$(build_scenario "$machine" 0)"
  check "$machine: retries once after a failed build" "exit=0 " "$(build_scenario "$machine" 1)"
  check "$machine: deletes the machines when the retry fails too" "exit=1 down die " "$(build_scenario "$machine" 2)"
done

if [ "$failures" = 0 ]; then echo "all passed"; else echo "$failures failed"; exit 1; fi
