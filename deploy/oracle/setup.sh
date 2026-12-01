#!/bin/bash
# Misconception Tutor model server on an Oracle Cloud "Always Free" Ampere A1 VM (ARM CPU, no GPU).
#
#   VM: VM.Standard.A1.Flex, 4 OCPU / 24 GB, Ubuntu 22.04 or 24.04 (aarch64), public IP.
#   Copy the adapter first:  scp LLM/{adapter_config.json,adapter_model.safetensors,chat_template.jinja} ubuntu@IP:/tmp/adapter/
#   Then run:                ssh ubuntu@IP 'sudo bash -s' < deploy/oracle/setup.sh
#
# It builds llama.cpp for the CPU, downloads the 4-bit Gemma 4 E4B base model, converts the LoRA adapter,
# and runs two services that start on every boot:
#   tutor-llm   llama-server on 127.0.0.1:8080 with your adapter (--lora), protected by an API key
#   caddy       HTTPS on :443 with a free Let's Encrypt certificate for <ip>.sslip.io
# The API key is written to /etc/tutor/api-key (use it as LLM_BACKEND_TOKEN).
set -euxo pipefail
exec > >(tee -a /var/log/tutor-setup.log) 2>&1

APP=/opt/tutor
BASE_GGUF_REPO="unsloth/gemma-4-E4B-it-GGUF"
BASE_GGUF_FILE="gemma-4-E4B-it-Q4_K_M.gguf"
BASE_HF_ID="unsloth/gemma-4-E4B-it"
PUBLIC_IP="$(curl -s https://checkip.amazonaws.com | tr -d '[:space:]')"
DOMAIN="${DOMAIN:-${PUBLIC_IP//./-}.sslip.io}"
THREADS="$(nproc)"

export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y build-essential cmake git python3-venv python3-pip curl debian-keyring debian-archive-keyring apt-transport-https gnupg

# --- firewall: Oracle's Ubuntu images reject everything but SSH in iptables ------------------
for port in 80 443; do
  iptables -C INPUT -p tcp --dport "$port" -j ACCEPT 2>/dev/null || iptables -I INPUT 5 -p tcp --dport "$port" -j ACCEPT
done
if command -v netfilter-persistent >/dev/null; then netfilter-persistent save; fi

mkdir -p "$APP/base" "$APP/adapter" /etc/tutor
cp -n /tmp/adapter/* "$APP/adapter/" 2>/dev/null || true
test -f "$APP/adapter/adapter_model.safetensors"

# --- llama.cpp for the ARM CPU ---------------------------------------------------------------
if [ ! -x "$APP/llama.cpp/build/bin/llama-server" ]; then
  rm -rf "$APP/llama.cpp"
  git clone --depth 1 https://github.com/ggml-org/llama.cpp "$APP/llama.cpp"
  cmake -S "$APP/llama.cpp" -B "$APP/llama.cpp/build" -DCMAKE_BUILD_TYPE=Release -DLLAMA_CURL=OFF -DGGML_NATIVE=ON
  cmake --build "$APP/llama.cpp/build" --config Release -j "$THREADS" --target llama-server
fi

# --- model files ------------------------------------------------------------------------------
python3 -m venv "$APP/venv"
"$APP/venv/bin/pip" install -q --upgrade pip
"$APP/venv/bin/pip" install -q "huggingface_hub<2"
if [ ! -f "$APP/base/$BASE_GGUF_FILE" ]; then
  "$APP/venv/bin/python" -c "from huggingface_hub import hf_hub_download as d; d('$BASE_GGUF_REPO', '$BASE_GGUF_FILE', local_dir='$APP/base')"
fi
if [ ! -f "$APP/tutor-lora-f16.gguf" ]; then
  "$APP/venv/bin/pip" install -q -r "$APP/llama.cpp/requirements/requirements-convert_lora_to_gguf.txt"
  "$APP/venv/bin/python" "$APP/llama.cpp/convert_lora_to_gguf.py" "$APP/adapter" \
    --base-model-id "$BASE_HF_ID" --outtype f16 --outfile "$APP/tutor-lora-f16.gguf"
fi

# --- API key (LLM_BACKEND_TOKEN) ----------------------------------------------------------------
if [ ! -s /etc/tutor/api-key ]; then
  umask 077
  "$APP/venv/bin/python" -c "import secrets; print(secrets.token_urlsafe(32))" > /etc/tutor/api-key
fi
chmod 600 /etc/tutor/api-key

# --- llama-server service -------------------------------------------------------------------------
TEMPLATE_ARGS=""
[ -f "$APP/adapter/chat_template.jinja" ] && TEMPLATE_ARGS="--chat-template-file $APP/adapter/chat_template.jinja"
cat > /etc/systemd/system/tutor-llm.service <<EOF
[Unit]
Description=Misconception Tutor model (llama.cpp, CPU)
After=network-online.target
Wants=network-online.target

[Service]
ExecStart=$APP/llama.cpp/build/bin/llama-server -m $APP/base/$BASE_GGUF_FILE --lora $APP/tutor-lora-f16.gguf \\
  --host 127.0.0.1 --port 8080 --api-key-file /etc/tutor/api-key \\
  -t $THREADS -c 8192 -np 1 --jinja --alias misconception-tutor-gemma4-e4b --no-webui \\
  --chat-template-kwargs '{"enable_thinking": false}' $TEMPLATE_ARGS
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF

# --- Caddy: HTTPS with an automatic certificate ------------------------------------------------
if ! command -v caddy >/dev/null; then
  curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/gpg.key' | gpg --dearmor --yes -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
  curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt' > /etc/apt/sources.list.d/caddy-stable.list
  apt-get update
  apt-get install -y caddy
fi
cat > /etc/caddy/Caddyfile <<EOF
$DOMAIN {
    reverse_proxy 127.0.0.1:8080 {
        transport http {
            read_timeout 600s
            write_timeout 600s
        }
    }
}
EOF

systemctl daemon-reload
systemctl enable --now tutor-llm
systemctl enable caddy
systemctl restart caddy
echo "LLM_BACKEND_URL=https://$DOMAIN"
echo "tutor setup complete"
