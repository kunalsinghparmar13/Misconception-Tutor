#!/usr/bin/env bash
# Host both fine-tuned models on your own GPU PC, always on, reachable by the app over HTTPS.
#
# Run inside Ubuntu (WSL2 on Windows, or a normal Ubuntu PC) with an NVIDIA GPU:
#     bash setup.sh
# Safe to run again: it updates the code and restarts the services.
#
# What it sets up
#   tutor-qwen   Qwen3.5-4B + LLM/humex  (Humo / Humex tutor)   on 127.0.0.1:8001
#   tutor-gemma  Gemma-4 E4B + LLM/      (main tutor)           on 127.0.0.1:8002
#   Both are systemd services: they start when the PC boots and restart if they crash.
#   Tailscale Funnel publishes them at a fixed address:
#       https://<pc-name>.<tailnet>.ts.net        -> Qwen
#       https://<pc-name>.<tailnet>.ts.net:8443   -> Gemma
#
# Options (environment variables)
#   REPO_URL       git URL of the project        (default: the GitHub repo)
#   APP_DIR        where to put the code         (default: ~/Misconception-Tutor)
#   QWEN_ADAPTER   folder under the repo for Qwen (default: LLM/humex; LLM/humex-v6 for the v6 adapter)
#   MODELS         "qwen gemma", "qwen" or "gemma" (default: both)
#   QWEN_EXTRA_ADAPTERS  more adapters next to Qwen's main one, picked per request
#                  (default: solver=LLM/humex, i.e. v4 for reasoning, when QWEN_ADAPTER is the v6 one)
#   SKIP_FUNNEL=1  do not publish with Tailscale (only reachable on this PC / your LAN)
set -euo pipefail

REPO_URL="${REPO_URL:-https://github.com/kunalsinghparmar13/Misconception-Tutor.git}"
APP_DIR="${APP_DIR:-$HOME/Misconception-Tutor}"
QWEN_ADAPTER="${QWEN_ADAPTER:-LLM/humex}"
MODELS="${MODELS:-qwen gemma}"
if [ "$QWEN_ADAPTER" = "LLM/humex-v6" ]; then QWEN_EXTRA_ADAPTERS="${QWEN_EXTRA_ADAPTERS-solver=LLM/humex}"; fi
QWEN_EXTRA_ADAPTERS="${QWEN_EXTRA_ADAPTERS:-}"
ENV_DIR=/etc/misconception-tutor
RUN_USER="$(id -un)"

say() { printf '\n\033[1;36m==> %s\033[0m\n' "$*"; }
die() { printf '\n\033[1;31mERROR: %s\033[0m\n' "$*" >&2; exit 1; }

# ---------------------------------------------------------------- 1. checks
say "Checking the GPU and systemd"
command -v nvidia-smi >/dev/null || die "nvidia-smi not found. Install the NVIDIA driver on Windows (WSL2 uses it), or on Ubuntu: sudo ubuntu-drivers install"
nvidia-smi --query-gpu=name,memory.total --format=csv,noheader
vram_mb=$(nvidia-smi --query-gpu=memory.total --format=csv,noheader,nounits | head -1 | tr -d ' ')
n_models=$(wc -w <<<"$MODELS")
if [ "$n_models" -ge 2 ] && [ "${vram_mb:-0}" -lt 11500 ]; then
  echo "Warning: ${vram_mb} MB of GPU memory. Both models in 4-bit need about 10-11 GB together."
  echo "         If one fails to load, run again with MODELS=qwen (or MODELS=gemma)."
fi
if [ "$(ps -p 1 -o comm=)" != "systemd" ]; then
  if grep -qi microsoft /proc/version; then
    sudo tee /etc/wsl.conf >/dev/null <<'EOF'
[boot]
systemd=true
EOF
    die "systemd was off in WSL. I turned it on. In Windows PowerShell run:  wsl --shutdown   then open Ubuntu and run this script again."
  fi
  die "This script needs systemd."
fi

# ---------------------------------------------------------------- 2. packages
say "Installing system packages"
sudo apt-get update -qq
sudo apt-get install -y -qq git git-lfs python3-venv python3-dev build-essential curl openssl >/dev/null
git lfs install --skip-repo >/dev/null

# ---------------------------------------------------------------- 3. code + adapters
say "Getting the code and the adapters (only the files the servers need)"
if [ -d "$APP_DIR/.git" ]; then
  git -C "$APP_DIR" pull --ff-only
else
  # Skip the big LFS files on clone (old checkpoints are GBs); pull only the adapters below.
  GIT_LFS_SKIP_SMUDGE=1 git clone "$REPO_URL" "$APP_DIR"
fi
include="$QWEN_ADAPTER/*,LLM/adapter_model.safetensors"
for pair in ${QWEN_EXTRA_ADAPTERS//,/ }; do include="$include,${pair#*=}/*"; done
git -C "$APP_DIR" lfs pull --include="$include"
for f in "$APP_DIR/$QWEN_ADAPTER/adapter_model.safetensors" "$APP_DIR/LLM/adapter_model.safetensors"; do
  [ "$(stat -c %s "$f")" -gt 1000000 ] || die "$f is still a Git LFS pointer. Check that git lfs is working."
done

# ---------------------------------------------------------------- 4. python env
say "Installing the model server (torch + unsloth). The first time this takes 5-15 minutes"
if [ ! -d "$APP_DIR/.venv-serve" ]; then python3 -m venv "$APP_DIR/.venv-serve"; fi
"$APP_DIR/.venv-serve/bin/pip" install -q --upgrade pip
"$APP_DIR/.venv-serve/bin/pip" install -q -r "$APP_DIR/LLM/serve/requirements-serve.txt"
"$APP_DIR/.venv-serve/bin/python" -c "import torch; assert torch.cuda.is_available(), 'torch cannot see the GPU'; print('torch', torch.__version__, 'GPU:', torch.cuda.get_device_name(0))"

# ---------------------------------------------------------------- 5. services
say "Creating the services"
sudo mkdir -p "$ENV_DIR"
write_env() {  # name port adapter model-name [extra-adapters]; keeps an existing token so the app keeps working
  local name=$1 port=$2 adapter=$3 label=$4 extra=${5:-} file="$ENV_DIR/$1.env" token=""
  if sudo test -f "$file"; then token=$(sudo sed -n 's/^MODEL_SERVER_TOKEN=//p' "$file"); fi
  [ -n "$token" ] || token=$(openssl rand -hex 32)
  sudo tee "$file" >/dev/null <<EOF
PORT=$port
LLM_ADAPTER_PATH=$APP_DIR/$adapter
LLM_MODEL_NAME=$label
MODEL_SERVER_TOKEN=$token
LLM_LOAD_4BIT=1
LLM_EXTRA_ADAPTERS=$extra
MODEL_MAX_QUEUE=3
HF_HOME=$HOME/.cache/huggingface
PYTHONUNBUFFERED=1
EOF
  sudo chmod 600 "$file"
}
write_unit() {  # name description
  sudo tee "/etc/systemd/system/tutor-$1.service" >/dev/null <<EOF
[Unit]
Description=$2
After=network-online.target
Wants=network-online.target
StartLimitIntervalSec=0

[Service]
User=$RUN_USER
WorkingDirectory=$APP_DIR
EnvironmentFile=$ENV_DIR/$1.env
ExecStart=$APP_DIR/.venv-serve/bin/python $APP_DIR/LLM/serve/model_server.py
Restart=always
RestartSec=15
TimeoutStartSec=infinity

[Install]
WantedBy=multi-user.target
EOF
}
for m in $MODELS; do
  case $m in
    qwen)  write_env qwen 8001 "$QWEN_ADAPTER" humex-qwen35-4b "$QWEN_EXTRA_ADAPTERS"
           write_unit qwen "Humex tutor model (Qwen3.5-4B LoRA) on :8001" ;;
    gemma) write_env gemma 8002 LLM misconception-tutor-gemma4-e4b
           write_unit gemma "Main tutor model (Gemma-4 E4B LoRA) on :8002" ;;
    *) die "Unknown model '$m' in MODELS (use qwen and/or gemma)" ;;
  esac
done
sudo systemctl daemon-reload

# Start one model at a time: both downloading base weights and loading at once is slow and can run out of memory.
say "Starting the models one by one (first run downloads the base models, ~10-20 minutes)"
for m in $MODELS; do
  port=$([ "$m" = qwen ] && echo 8001 || echo 8002)
  sudo systemctl enable "tutor-$m" >/dev/null
  sudo systemctl restart "tutor-$m"
  for _ in $(seq 1 240); do
    if curl -fs "http://127.0.0.1:$port/health" | grep -q '"model_loaded": *true'; then echo "  $m ready on :$port"; break; fi
    if ! systemctl is-active -q "tutor-$m"; then echo "  $m is restarting, see: journalctl -u tutor-$m -n 50"; fi
    sleep 10
  done
done

# ---------------------------------------------------------------- 6. public HTTPS address
host_url=""
if [ "${SKIP_FUNNEL:-0}" != "1" ]; then
  say "Publishing with Tailscale Funnel (fixed https address, no router setup)"
  command -v tailscale >/dev/null || curl -fsSL https://tailscale.com/install.sh | sh
  if ! tailscale status >/dev/null 2>&1; then
    echo "Open the link below in a browser and sign in to Tailscale (free):"
    sudo tailscale up
  fi
  for m in $MODELS; do
    if [ "$m" = qwen ]; then sudo tailscale funnel --bg --https=443 http://127.0.0.1:8001;
    else sudo tailscale funnel --bg --https=8443 http://127.0.0.1:8002; fi
  done
  host_url="https://$(tailscale status --json | python3 -c 'import json,sys; print(json.load(sys.stdin)["Self"]["DNSName"].rstrip("."))')"
fi

# ---------------------------------------------------------------- 7. what to put in the app
say "Done. Put these lines in the app's .env file (keep them secret):"
for m in $MODELS; do
  token=$(sudo sed -n 's/^MODEL_SERVER_TOKEN=//p' "$ENV_DIR/$m.env")
  if [ "$m" = qwen ]; then
    if [ -n "$host_url" ]; then url="$host_url"; else url="http://<this-pc-ip>:8001"; fi
    echo "HUMEX_MODEL_URL=$url"
    echo "HUMEX_MODEL_TOKEN=$token"
  else
    if [ -n "$host_url" ]; then url="$host_url:8443"; else url="http://<this-pc-ip>:8002"; fi
    echo "LLM_BACKEND_URL=$url"
    echo "LLM_BACKEND_TOKEN=$token"
  fi
done
echo
echo "Check any time with:  bash $APP_DIR/deploy/home-pc/status.sh"
