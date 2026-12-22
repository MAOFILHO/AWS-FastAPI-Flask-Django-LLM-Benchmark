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
  # shellcheck disable=SC2329,SC2317  # the stubs are called by build_images (SC2317 on shellcheck <0.10)
  (
    die() { echo "die"; exit 1; }
    say() { :; }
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
  check "$machine: stops when the retry fails too" "exit=1 die " "$(build_scenario "$machine" 2)"
done

# cmd_run scenario: AWS, the network and both machines are stubs; the step named in $1 fails.
# Prints the exit code, whether the stack was deleted, and whether local run state is left.
run_scenario() {
  # shellcheck disable=SC2329,SC2317,SC2034  # the stubs and settings are used by cmd_run (SC2317 on shellcheck <0.10)
  (
    fail=$1  # not local: the exit trap runs after function locals are gone
    tmp=$(mktemp -d)
    STATE=$tmp/state LEDGER=$tmp/ledger.tsv STACK=test APP_KEY=/k AWS_REGION=test
    BUDGET_TARGET=25 BUDGET_HARD_STOP=30
    load cmd_run; load build_images; load wait_ready; load delete_on_setup_failure; load cmd_down_stack
    die() { echo "error: $*" >&2; exit 1; }
    say() { :; }
    sleep() { :; }
    size_config() { APP_TYPE=a LOAD_TYPE=b HOURLY=0.01; }
    cmd_preflight() { :; }
    pick_subnet() { VPC_ID=v SUBNET_ID=s; }
    stack_output() { echo 10.0.0.1; }
    spent() { echo 0; }
    curl() { echo 1.2.3.4; }
    git() {
      case $1 in
        diff) [ "$fail" != dirty ] ;;
        rev-parse) echo abc ;;
        *) echo archive ;;
      esac
    }
    aws() {
      case "$1 $2" in
        "cloudformation deploy") [ "$fail" != deploy ] ;;
        "cloudformation delete-stack") echo deleted >> "$tmp/events"; [ "$fail" != undeletable ] ;;
        "ssm get-parameter") echo key ;;
        *) true ;;
      esac
    }
    on() {
      cat > /dev/null
      case "$fail:$*" in
        ready:*cloud-init*|copy:*tar\ -x*|build:*mock-llm*|launch:*setsid*|undeletable:*cloud-init*) return 1 ;;
        interrupt:*cloud-init*) sh -c 'kill -INT $PPID' ;;  # as if Ctrl-C were pressed during setup
        hangup:*cloud-init*) sh -c 'kill -HUP $PPID' ;;     # as if the terminal were closed
      esac
    }
    (set -euo pipefail; cmd_run --size rehearsal --yes -- --variants mock --rates 25 --warmup 1 --measure 1) \
      < /dev/null > /dev/null 2>&1
    code=$?
    printf 'exit=%s %s state=%s\n' "$code" "$( [ -f "$tmp/events" ] && echo deleted || echo kept)" \
      "$( [ -d "$STATE" ] && echo left || echo gone)"
    rm -rf "$tmp"
  )
}

check "run: a run that starts keeps its machines" "exit=0 kept state=left" "$(run_scenario none)"
check "run: a check before creation deletes nothing" "exit=1 kept state=gone" "$(run_scenario dirty)"
for step in deploy ready copy build launch; do
  check "run: failing at '$step' deletes the machines" "exit=1 deleted state=gone" "$(run_scenario "$step")"
done
check "run: Ctrl-C during setup deletes the machines" "exit=130 deleted state=gone" "$(run_scenario interrupt)"
check "run: closing the terminal during setup deletes the machines" "exit=129 deleted state=gone" "$(run_scenario hangup)"
check "run: a failed delete keeps the state for 'down'" "exit=1 deleted state=left" "$(run_scenario undeletable)"

if [ "$failures" = 0 ]; then echo "all passed"; else echo "$failures failed"; exit 1; fi
