#!/usr/bin/env bash
# Show whether both model services are up, loaded, reachable from the internet, and how much GPU they use.
set -uo pipefail

for m in qwen gemma; do
  systemctl list-unit-files "tutor-$m.service" >/dev/null 2>&1 || continue
  port=$([ "$m" = qwen ] && echo 8001 || echo 8002)
  printf '%-6s service: %-8s health: %s\n' "$m" "$(systemctl is-active "tutor-$m")" \
    "$(curl -fs --max-time 5 "http://127.0.0.1:$port/health" || echo 'not answering')"
done

if command -v tailscale >/dev/null; then
  echo; echo "Public addresses:"; tailscale funnel status 2>/dev/null | grep -E 'https://|proxy' || echo "  funnel is off"
fi

echo; nvidia-smi --query-gpu=name,memory.used,memory.total,utilization.gpu --format=csv
echo; echo "Logs: journalctl -u tutor-qwen -f    |    journalctl -u tutor-gemma -f"
