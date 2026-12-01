#!/bin/bash
# Keep resuming the test until every case has an answer (macOS may stop a big model when memory runs short).
# Usage: ./run_until_done.sh results/v4.jsonl   (set HUMO_ADAPTER for another adapter)
out="$1"; total=$(wc -l < cases.jsonl)
for try in $(seq 1 15); do
  done_n=$( [ -f "$out" ] && wc -l < "$out" || echo 0 )
  [ "$done_n" -ge "$total" ] && { echo "all $total done"; exit 0; }
  echo "try $try: $done_n/$total done" >> "${out%.jsonl}.log"
  PYTORCH_ENABLE_MPS_FALLBACK=1 HF_HUB_OFFLINE=1 .venv/bin/python run_eval.py cases.jsonl "$out" >> "${out%.jsonl}.log" 2>&1
  echo "exit $?" >> "${out%.jsonl}.log"
done
echo "stopped after 15 tries: $(wc -l < "$out")/$total"
