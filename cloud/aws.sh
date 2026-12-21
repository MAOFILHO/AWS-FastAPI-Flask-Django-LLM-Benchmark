#!/usr/bin/env bash
# Run the benchmark on two dedicated AWS machines, created and deleted as one CloudFormation stack.
#
#   cloud/aws.sh preflight                       check the AWS CLI, login and vCPU quota
#   cloud/aws.sh budget you@example.com          one-time: email alerts at 80% and 100% of $25/month
#   cloud/aws.sh run --size rehearsal|published [--yes] -- <bench/run.py options>
#   cloud/aws.sh status                          progress of the current run
#   cloud/aws.sh fetch                           copy results to results/<run>/
#   cloud/aws.sh wait                            wait for the run to finish, fetch, then delete everything
#   cloud/aws.sh down                            fetch what exists, then delete everything
#
# Every run is capped: both machines terminate themselves after the planned time plus a margin,
# and the script refuses to start if the estimated total in cloud/ledger.tsv would pass $30.
set -euo pipefail

cd "$(dirname "$0")/.."
STACK=llm-backend-bench
STATE=cloud/.state
LEDGER=cloud/ledger.tsv
BUDGET_TARGET=25
BUDGET_HARD_STOP=30
export AWS_REGION=${AWS_REGION:-${AWS_DEFAULT_REGION:-us-east-1}}
export AWS_PAGER=""

die() { echo "error: $*" >&2; exit 1; }
say() { echo "== $*"; }

# On-demand Linux prices in us-east-1, USD/hour, checked December 2026.
size_config() {
  case $1 in
    rehearsal) APP_TYPE=t4g.small; LOAD_TYPE=t4g.small; HOURLY=0.0336 ;;  # burstable: fine for testing scripts, never published
    published) APP_TYPE=c7g.xlarge; LOAD_TYPE=c7g.2xlarge; HOURLY=0.435 ;;
    *) die "--size must be rehearsal or published" ;;
  esac
  HOURLY=$(python3 -c "print($HOURLY + 2 * 0.005 + 2 * 30 * 0.08 / 730)")  # + public IPv4 + 30 GB gp3 each
}

ssh_opts() {
  echo -i "$STATE/key.pem" -o StrictHostKeyChecking=accept-new -o UserKnownHostsFile="$STATE/known_hosts" \
    -o ConnectTimeout=10 -o BatchMode=yes -o ServerAliveInterval=30
}
on() {  # on app|load COMMAND
  local ip
  if [ "$1" = app ]; then ip=$APP_PUBLIC; else ip=$LOAD_PUBLIC; fi
  shift
  # shellcheck disable=SC2046,SC2029  # word splitting and client-side expansion are intended
  ssh $(ssh_opts) "ubuntu@$ip" "$@"
}
APP_KEY=/home/ubuntu/.ssh/app_key  # on the load machine; absolute because run.py starts in ~/bench
bench_running() {  # the [b] keeps pgrep from matching the remote shell that runs this very command
  on load "pgrep -f '[b]ench/run.py' > /dev/null"
}

load_state() {
  [ -f "$STATE/run.env" ] || die "no cloud run in progress ($STATE/run.env is missing)"
  # shellcheck disable=SC1091
  . "$STATE/run.env"
}

stack_output() {
  aws cloudformation describe-stacks --stack-name "$STACK" \
    --query "Stacks[0].Outputs[?OutputKey=='$1'].OutputValue" --output text
}

spent() {
  [ -f "$LEDGER" ] || { echo 0; return; }
  awk -F'\t' '{ s += $3 } END { printf "%.2f", s }' "$LEDGER"
}

cmd_preflight() {
  command -v aws >/dev/null || die "install the AWS CLI first: brew install awscli"
  aws sts get-caller-identity --query Account --output text >/dev/null \
    || die "not logged in to AWS: run 'aws configure' or 'aws sso login'"
  say "AWS login works; region $AWS_REGION"
  [ "$AWS_REGION" = us-east-1 ] || echo "note: cost estimates use us-east-1 prices"
  local quota
  quota=$(aws service-quotas get-service-quota --service-code ec2 --quota-code L-1216C47A \
    --query Quota.Value --output text 2>/dev/null || echo unknown)
  say "on-demand standard vCPU quota: $quota (a published run needs 12)"
  say "estimated spend so far: \$$(spent) of \$$BUDGET_HARD_STOP"
}

cmd_budget() {
  local email=${1:-}
  [ -n "$email" ] || die "usage: cloud/aws.sh budget you@example.com"
  local account
  account=$(aws sts get-caller-identity --query Account --output text)
  local notifications=""
  for pct in 80 100; do
    notifications+="{\"Notification\":{\"NotificationType\":\"ACTUAL\",\"ComparisonOperator\":\"GREATER_THAN\",\"Threshold\":$pct,\"ThresholdType\":\"PERCENTAGE\"},\"Subscribers\":[{\"SubscriptionType\":\"EMAIL\",\"Address\":\"$email\"}]},"
  done
  # IncludeCredit false: credits are counted as spending, so the alert means the same with or without them.
  aws budgets create-budget --account-id "$account" \
    --budget "{\"BudgetName\":\"$STACK\",\"BudgetLimit\":{\"Amount\":\"$BUDGET_TARGET\",\"Unit\":\"USD\"},\"TimeUnit\":\"MONTHLY\",\"BudgetType\":\"COST\",\"CostTypes\":{\"IncludeCredit\":false,\"IncludeRefund\":false}}" \
    --notifications-with-subscribers "[${notifications%,}]"
  say "budget alert created: \$$BUDGET_TARGET/month, emails at 80% and 100%"
}

pick_subnet() {
  local zones_app zones_load zone
  zones_app=$(aws ec2 describe-instance-type-offerings --location-type availability-zone \
    --filters "Name=instance-type,Values=$APP_TYPE" --query 'InstanceTypeOfferings[].Location' --output text)
  zones_load=$(aws ec2 describe-instance-type-offerings --location-type availability-zone \
    --filters "Name=instance-type,Values=$LOAD_TYPE" --query 'InstanceTypeOfferings[].Location' --output text)
  zones_load=$(printf "%s" "$zones_load" | tr -s "[:space:]" " ")
  for zone in $zones_app; do
    case " $zones_load " in *" $zone "*) ;; *) continue ;; esac
    SUBNET_ID=$(aws ec2 describe-subnets --filters Name=default-for-az,Values=true "Name=availability-zone,Values=$zone" \
      --query 'Subnets[0].SubnetId' --output text)
    if [ "$SUBNET_ID" != None ]; then
      VPC_ID=$(aws ec2 describe-subnets --subnet-ids "$SUBNET_ID" --query 'Subnets[0].VpcId' --output text)
      return
    fi
  done
  die "no default subnet in $AWS_REGION offers both $APP_TYPE and $LOAD_TYPE"
}

build_images() {  # build on both machines; retry once, since downloads can fail briefly
  local attempt app_pid load_pid ok
  for attempt in 1 2; do
    on app "cd bench && docker compose --profile '*' build --quiet fastapi-eventloop fastapi-threads django-eventloop django-threads flask-threads flask-gevent" &
    app_pid=$!
    on load "cd bench && docker compose --profile '*' build --quiet mock-llm k6" &
    load_pid=$!
    ok=1
    wait "$app_pid" || ok=0
    wait "$load_pid" || ok=0
    [ "$ok" = 1 ] && return 0
    [ "$attempt" = 1 ] && { say "an image build failed; retrying once in 30 seconds"; sleep 30; }
  done
  die "image build failed twice"
}

wait_ready() {  # wait_ready app|load
  for _ in $(seq 60); do
    if on "$1" true 2>/dev/null; then
      on "$1" cloud-init status --wait >/dev/null || die "$1 machine setup failed: see /var/log/cloud-init-output.log"
      return
    fi
    sleep 5
  done
  die "$1 machine never accepted SSH"
}

delete_on_setup_failure() {  # trap, armed only between stack creation and benchmark launch
  local code=$?
  code=${1:-$code}
  [ "$code" = 0 ] && code=1  # any exit while armed is a failure (on SIGHUP, $? can still be 0)
  trap - EXIT INT TERM HUP
  echo "error: setup failed; deleting the machines so they stop costing money" >&2 || true
  if cmd_down_stack; then
    rm -rf "$STATE"
    echo "error: everything was deleted" >&2 || true
  else
    echo "error: deleting failed; run 'cloud/aws.sh down'" >&2 || true
  fi
  exit "$code"
}

cmd_run() {
  local size="" yes=""
  while [ $# -gt 0 ]; do
    case $1 in
      --size) size=$2; shift 2 ;;
      --yes) yes=1; shift ;;
      --) shift; break ;;
      *) die "unknown option $1 (bench/run.py options go after --)" ;;
    esac
  done
  [ -n "$size" ] || die "usage: cloud/aws.sh run --size rehearsal|published [--yes] -- <bench/run.py options>"
  [ $# -gt 0 ] || die "give bench/run.py options after --, e.g. -- --variants fastapi-eventloop --rates 150"
  size_config "$size"
  [ ! -f "$STATE/run.env" ] || die "a cloud run already exists; run 'cloud/aws.sh down' first"
  git diff --quiet HEAD || die "commit your changes first: the machines get a copy of the last commit"
  cmd_preflight

  local plan minutes cap cost total
  plan=$(python3 bench/run.py "$@" --plan)
  minutes=$(python3 -c "import json,sys; print(json.loads(sys.argv[1])['minutes'])" "$plan")
  cap=$((minutes + 45))  # about 15 minutes of setup plus a 30-minute margin
  [ "$cap" -le 1440 ] || die "plan takes $minutes minutes; split it into runs under 23 hours"
  cost=$(python3 -c "print(f'{$cap / 60 * $HOURLY:.2f}')")
  total=$(python3 -c "print(f'{$(spent) + $cost:.2f}')")
  cat <<EOF

  Machines:        $APP_TYPE (Variant) + $LOAD_TYPE (k6 and Mock LLM), region $AWS_REGION
  Plan:            $plan
  Self-destruct:   after $cap minutes
  Cost:            at most \$$cost (estimate, on-demand prices)
  Spend after it:  \$$total of the \$$BUDGET_HARD_STOP hard stop

EOF
  python3 -c "import sys; sys.exit($total > $BUDGET_HARD_STOP)" || die "this run would pass the \$$BUDGET_HARD_STOP hard stop"
  python3 -c "import sys; sys.exit($total > $BUDGET_TARGET)" || echo "warning: this passes the \$$BUDGET_TARGET target"
  if [ -z "$yes" ]; then
    read -r -p "Type yes to create the machines: " answer
    [ "$answer" = yes ] || die "cancelled"
  fi

  pick_subnet
  mkdir -p "$STATE"
  local run_id out ssh_cidr
  run_id=$(date -u +%Y%m%d-%H%M%S)
  out="cloud-$size-$run_id"
  ssh_cidr="$(curl -fsS https://checkip.amazonaws.com | tr -d '[:space:]')/32"
  say "creating the stack (about 3 minutes)"
  printf '%s\t%s\t%s\t%s\n' "$run_id" "$size" "$cost" "$*" >> "$LEDGER"
  # exit codes are 128 + signal number
  trap delete_on_setup_failure EXIT
  trap 'delete_on_setup_failure 129' HUP
  trap 'delete_on_setup_failure 130' INT
  trap 'delete_on_setup_failure 143' TERM
  aws cloudformation deploy --stack-name "$STACK" --template-file cloud/stack.yaml \
    --tags Project=$STACK "RunId=$run_id" \
    --parameter-overrides AppInstanceType="$APP_TYPE" LoadInstanceType="$LOAD_TYPE" SelfDestructMinutes="$cap" \
      SshCidr="$ssh_cidr" VpcId="$VPC_ID" SubnetId="$SUBNET_ID" \
    || die "stack creation failed"

  APP_PUBLIC=$(stack_output AppPublicIp); LOAD_PUBLIC=$(stack_output LoadPublicIp)
  local app_private load_private
  app_private=$(stack_output AppPrivateIp); load_private=$(stack_output LoadPrivateIp)
  aws ssm get-parameter --name "/ec2/keypair/$(stack_output KeyPairId)" --with-decryption \
    --query Parameter.Value --output text > "$STATE/key.pem"
  chmod 600 "$STATE/key.pem"
  cat > "$STATE/run.env" <<EOF
RUN_ID=$run_id
OUT=$out
APP_PUBLIC=$APP_PUBLIC
LOAD_PUBLIC=$LOAD_PUBLIC
ENDS_AT=$(python3 -c "import time; print(int(time.time()) + $cap * 60)")
EOF

  say "waiting for both machines to finish installing Docker"
  wait_ready app
  wait_ready load
  say "copying commit $(git rev-parse --short HEAD) and building images"
  for role in app load; do
    git archive --format=tar HEAD | on $role "mkdir -p bench && tar -x -C bench && echo $(git rev-parse HEAD) > bench/COMMIT"
  done
  on load "mkdir -p .ssh && cat > $APP_KEY && chmod 600 $APP_KEY" < "$STATE/key.pem"
  build_images

  local app_ssh="ssh -i $APP_KEY -o StrictHostKeyChecking=accept-new -o ControlMaster=auto -o ControlPath=/tmp/cm-%C -o ControlPersist=30m ubuntu@$app_private"
  local args=("$@" --out "$out" --app-ssh "$app_ssh" --app-url "http://$app_private:8000"
    --llm-url "http://$load_private:9000" --host-info "aws $AWS_REGION app=$APP_TYPE load=$LOAD_TYPE")
  [ "$size" = published ] && args+=(--published)
  printf 'cd ~/bench && exec python3 bench/run.py %s > run.log 2>&1\n' "$(printf '%q ' "${args[@]}")" \
    | on load "cat > bench/start.sh"
  on load "setsid nohup bash bench/start.sh > /dev/null 2>&1 < /dev/null &"
  trap - EXIT INT TERM HUP  # the benchmark is running: from here, self-destruct and 'down' take over
  say "benchmark started: results will be in results/$out"
  say "check progress with 'cloud/aws.sh status'; machines self-destruct after $cap minutes"
}

cmd_status() {
  load_state
  on load "tail -n 15 bench/run.log 2>/dev/null"
  if bench_running; then echo RUNNING; else echo FINISHED; fi
  echo "self-destruct in $(( (ENDS_AT - $(date +%s)) / 60 )) minutes"
}

cmd_fetch() {
  load_state
  mkdir -p "results/$OUT"
  # shellcheck disable=SC2046
  scp -q $(ssh_opts) -r "ubuntu@$LOAD_PUBLIC:bench/results/$OUT/." "results/$OUT/" 2>/dev/null || true
  # shellcheck disable=SC2046
  scp -q $(ssh_opts) "ubuntu@$LOAD_PUBLIC:bench/run.log" "results/$OUT/run.log" 2>/dev/null || true
  say "$(find "results/$OUT" -name '*.json' | wc -l | tr -d ' ') results in results/$OUT"
}

cmd_wait() {
  load_state
  local code
  while :; do
    code=0; bench_running 2>/dev/null || code=$?
    [ "$code" = 1 ] && break  # 1 = runner gone; ssh failures (255) count as still running
    [ "$(date +%s)" -lt "$ENDS_AT" ] || break
    sleep 300
  done
  cmd_down
}

cmd_down_stack() {  # chained with &&, since callers may run it where set -e is off
  aws cloudformation delete-stack --stack-name "$STACK" \
    && aws cloudformation wait stack-delete-complete --stack-name "$STACK"
}

cmd_down() {
  if [ -f "$STATE/run.env" ]; then
    cmd_fetch || true
  fi
  say "deleting the stack: machines, disks, key and firewall rules"
  cmd_down_stack
  rm -rf "$STATE"
  say "nothing is left running"
}

case ${1:-} in
  preflight|budget|run|status|fetch|wait|down) c=$1; shift; "cmd_$c" "$@" ;;
  *) sed -n '2,13p' "$0" | sed 's/^# \{0,1\}//'; exit 1 ;;
esac
