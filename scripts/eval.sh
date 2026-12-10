#!/usr/bin/env bash
# Repeat the full evaluation with one command (this is how eval/results/final-* was produced):
#   faithfulness check -> ground truth -> all systems x all cases x k trials (parallel shards)
#   -> merged summary + charts.
#
#   scripts/eval.sh                                   # all 25 cases, baseline+agent_v1+agent, k=3, 5 shards
#   SPLIT=dev TRIALS=1 SYSTEMS=agent scripts/eval.sh  # smaller run
#   PY=/path/to/python scripts/eval.sh
#
# Cost estimate (claude-haiku-5.5): ~$0.0125 per agent trial, ~$0.001 per baseline trial, plus judge
# calls; the full default run (225 trials) cost about $2.
set -euo pipefail
cd "$(dirname "$0")/.."
PY="${PY:-python}"
SPLIT="${SPLIT:-all}"; TRIALS="${TRIALS:-3}"; WORKERS="${WORKERS:-5}"
SYSTEMS="${SYSTEMS:-baseline,agent_v1,agent}"
OUT="${OUT:-eval/results/run-$(date +%Y%m%d-%H%M%S)}"
mkdir -p "$OUT"

"$PY" -m bfcl_probe.grader.faithfulness
"$PY" eval/establish_ground_truth.py --split "$SPLIT"

pids=()
for ((i = 0; i < WORKERS; i++)); do
  "$PY" eval/run_eval.py --split "$SPLIT" --systems "$SYSTEMS" --trials "$TRIALS" \
      --out "$OUT" --shard "$i/$WORKERS" > "$OUT/log.shard$i.txt" 2>&1 &
  pids+=($!)
done
fail=0
for p in "${pids[@]}"; do wait "$p" || fail=1; done
[ "$fail" -eq 0 ] || echo "WARNING: a shard exited with an error; see $OUT/log.shard*.txt" >&2

"$PY" eval/summarize.py "$OUT"
"$PY" eval/plots.py "$OUT"
echo "results: $OUT"
