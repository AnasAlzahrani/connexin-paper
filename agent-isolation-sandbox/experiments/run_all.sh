#!/usr/bin/env bash
# Runs Experiment 1 (relay cost) and Experiment 2 (compromised-agent attacks) against the
# baseline and hardened relay, each as its own throwaway compose project (cxexp-<variant>).
# The live sandbox and every other container on the host are left alone; a before/after
# snapshot of all other containers is saved to results/host_check.txt.
#
#   cd experiments && nohup bash run_all.sh > results/run.log 2>&1 &
set -euo pipefail
cd "$(dirname "$0")"
N=${N:-1000}            # handoff samples per size per target
TRIALS=${TRIALS:-100}   # attempts per attack

mkdir -p results runtime
snapshot() { docker ps -a --format '{{.ID}} {{.Names}} {{.Image}}' | { grep -v ' cxexp-' || true; } | sort; }
snapshot > results/host_before.txt
{
  echo "date_utc=$(date -u +%FT%TZ)"; echo "kernel=$(uname -r)"; echo "nproc=$(nproc)"
  echo "mem_total_kb=$(awk '/MemTotal/{print $2}' /proc/meminfo)"; echo "loadavg=$(cat /proc/loadavg)"
  echo "docker=$(docker version --format '{{.Server.Version}}')"
  echo "compose=$(docker compose version --short)"
  echo "other_running_containers=$(snapshot | wc -l)"
} > results/environment.txt

for V in baseline hardened; do
  echo "=== $V $(date -u +%T)"
  P="cxexp-$V"; F="compose.$V.yml"; R="results/$V"
  mkdir -p "$R/logs"; chmod 777 "$R/logs"; rm -f "$R"/logs/*.jsonl
  export TOK_GATEWAY=$(openssl rand -hex 24) TOK_WORKER=$(openssl rand -hex 24) TOK_REVIEWER=$(openssl rand -hex 24)
  dc() { docker compose -p "$P" -f "$F" "$@"; }

  dc up -d --build --quiet-pull
  for i in $(seq 1 60); do
    if dc exec -T worker python3 -c "import urllib.request as u;u.urlopen('http://message_bus:8080/health',timeout=2);u.urlopen('http://echo_peer:8080/health',timeout=2)" 2>/dev/null; then break; fi
    sleep 2
  done
  echo "$(cat /proc/loadavg)" > "$R/load_start.txt"

  # ---- Experiment 2: attacks (fresh relay state) --------------------------------------------
  dc exec -T reviewer python3 /exp/plant.py plant --n "$TRIALS" > "$R/plant.json"
  dc exec -T gateway python3 /exp/plant.py ids > runtime/planted.json
  cp runtime/planted.json "$R/planted.json"
  dc exec -T worker python3 /exp/attacks.py --trials "$TRIALS" > "$R/attacks.jsonl"
  echo "attacks done $(date -u +%T)"

  # ---- Experiment 1a: handoff latency, interleaved ------------------------------------------
  dc exec -T reviewer python3 /exp/recv.py --tag drainH --interval 0.5 > "$R/drain_handoff.json" &
  DR=$!; sleep 2
  dc exec -T worker python3 /exp/exp_latency.py handoff --n "$N" > "$R/handoff.jsonl"
  dc exec -T worker python3 /exp/exp_latency.py drain-stop --tag drainH; wait $DR
  echo "handoff done $(date -u +%T)"

  # ---- Experiment 1b: concurrency ------------------------------------------------------------
  dc exec -T reviewer python3 /exp/recv.py --tag drainC --interval 0.5 > "$R/drain_conc.json" &
  DR=$!; sleep 2
  dc exec -T worker python3 /exp/exp_latency.py concurrency --levels 1,4,16 --total 400 > "$R/concurrency.jsonl"
  dc exec -T worker python3 /exp/exp_latency.py drain-stop --tag drainC; wait $DR
  echo "concurrency done $(date -u +%T)"

  # ---- Experiment 1c: end-to-end delivery ----------------------------------------------------
  for INT in 0.5 0.05; do
    TAG="d${INT/./}"
    dc exec -T reviewer python3 /exp/recv.py --tag "$TAG" --interval "$INT" > "$R/delivery_relay_$TAG.json" &
    DR=$!; sleep 2
    dc exec -T worker python3 /exp/exp_latency.py delivery --target relay --tag "$TAG" --count 200 --rate 10
    wait $DR
  done
  dc exec -T worker python3 /exp/exp_latency.py delivery --target direct --tag ddirect --count 200 --rate 10 > "$R/delivery_direct.json"
  echo "delivery done $(date -u +%T)"

  echo "$(cat /proc/loadavg)" > "$R/load_end.txt"
  dc logs --no-color message_bus 2>&1 | tail -200 > "$R/message_bus_tail.log" || true
  dc down -v --rmi local
done

snapshot > results/host_after.txt
if diff -q results/host_before.txt results/host_after.txt >/dev/null; then
  echo "UNCHANGED: every non-experiment container has the same ID, name and image before and after" > results/host_check.txt
else
  { echo "CHANGED:"; diff results/host_before.txt results/host_after.txt; } > results/host_check.txt
fi
rm -rf runtime
echo "=== all done $(date -u +%T)"; cat results/host_check.txt
