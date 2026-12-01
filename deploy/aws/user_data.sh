#!/bin/bash
# EC2 first-boot setup for the Misconception Tutor model server (runs once, as cloud-init user data).
#
# Instance: g4dn.xlarge (NVIDIA T4) with the "Deep Learning Base OSS Nvidia Driver GPU AMI (Ubuntu 22.04)".
# It builds llama.cpp with CUDA, downloads the 4-bit Gemma 4 E4B base model, converts the LoRA adapter
# from S3 to GGUF, and installs three systemd units:
#   tutor-llm.service      llama-server on 127.0.0.1:8080 (your adapter applied with --lora)
#   nginx                  HTTPS on :443 in front of it (self-signed; the wake Lambda is the only caller)
#   tutor-idle.timer       stops the instance after IDLE_MINUTES with no tutor requests
# On every later boot the units start by themselves, so a stopped instance only needs to be started.
#
# Placeholders replaced when the instance is launched: __REGION__, __BUCKET__, __TOKEN_PARAM__.
set -euxo pipefail
exec > >(tee -a /var/log/tutor-setup.log) 2>&1

REGION="__REGION__"
BUCKET="__BUCKET__"
TOKEN_PARAM="__TOKEN_PARAM__"
IDLE_MINUTES=20
BASE_GGUF_REPO="unsloth/gemma-4-E4B-it-GGUF"
BASE_GGUF_FILE="gemma-4-E4B-it-Q4_K_M.gguf"
BASE_HF_ID="unsloth/gemma-4-E4B-it"
APP=/opt/tutor

export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y build-essential cmake git python3-venv python3-pip nginx openssl curl unzip
command -v aws || (curl -sSL "https://awscli.amazonaws.com/awscli-exe-linux-x86_64.zip" -o /tmp/awscli.zip \
  && unzip -q /tmp/awscli.zip -d /tmp && /tmp/aws/install)

mkdir -p "$APP/base" "$APP/adapter"

# --- llama.cpp with CUDA (sm_75 = T4) -----------------------------------------------------
if [ ! -x "$APP/llama.cpp/build/bin/llama-server" ]; then
  rm -rf "$APP/llama.cpp"
  git clone --depth 1 https://github.com/ggml-org/llama.cpp "$APP/llama.cpp"
  export PATH=/usr/local/cuda/bin:$PATH
  cmake -S "$APP/llama.cpp" -B "$APP/llama.cpp/build" -DGGML_CUDA=ON -DCMAKE_CUDA_ARCHITECTURES=75 \
    -DLLAMA_CURL=OFF -DCMAKE_BUILD_TYPE=Release -DGGML_CUDA_FA=OFF
  cmake --build "$APP/llama.cpp/build" --config Release -j "$(nproc)" --target llama-server
fi

# --- model files ----------------------------------------------------------------------------
python3 -m venv "$APP/venv"
"$APP/venv/bin/pip" install -q --upgrade pip
"$APP/venv/bin/pip" install -q "huggingface_hub<2"
if [ ! -f "$APP/base/$BASE_GGUF_FILE" ]; then
  "$APP/venv/bin/python" -c "from huggingface_hub import hf_hub_download as d; d('$BASE_GGUF_REPO', '$BASE_GGUF_FILE', local_dir='$APP/base')"
fi
aws s3 cp --region "$REGION" "s3://$BUCKET/adapter/" "$APP/adapter/" --recursive
if [ ! -f "$APP/tutor-lora-f16.gguf" ]; then
  "$APP/venv/bin/pip" install -q -r "$APP/llama.cpp/requirements/requirements-convert_lora_to_gguf.txt"
  "$APP/venv/bin/python" "$APP/llama.cpp/convert_lora_to_gguf.py" "$APP/adapter" \
    --base-model-id "$BASE_HF_ID" --outtype f16 --outfile "$APP/tutor-lora-f16.gguf"
fi

# --- llama-server service ------------------------------------------------------------------
cat > "$APP/start-llm.sh" <<EOF
#!/bin/bash
set -euo pipefail
umask 077
mkdir -p /run/tutor
aws ssm get-parameter --region "$REGION" --name "$TOKEN_PARAM" --with-decryption \
  --query Parameter.Value --output text > /run/tutor/api-key
TEMPLATE_ARGS=()
[ -f "$APP/adapter/chat_template.jinja" ] && TEMPLATE_ARGS=(--chat-template-file "$APP/adapter/chat_template.jinja")
exec "$APP/llama.cpp/build/bin/llama-server" -m "$APP/base/$BASE_GGUF_FILE" --lora "$APP/tutor-lora-f16.gguf" \\
  --host 127.0.0.1 --port 8080 --api-key-file /run/tutor/api-key \\
  -ngl 999 -c 8192 -np 2 --jinja --alias misconception-tutor-gemma4-e4b --no-webui \\
  --chat-template-kwargs '{"enable_thinking": false}' "\${TEMPLATE_ARGS[@]}"
EOF
chmod 755 "$APP/start-llm.sh"

cat > /etc/systemd/system/tutor-llm.service <<EOF
[Unit]
Description=Misconception Tutor model (llama.cpp)
After=network-online.target
Wants=network-online.target

[Service]
ExecStart=$APP/start-llm.sh
Restart=on-failure
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF

# --- HTTPS front door ----------------------------------------------------------------------
mkdir -p /etc/nginx/tutor
if [ ! -f /etc/nginx/tutor/cert.pem ]; then
  openssl req -x509 -newkey rsa:2048 -nodes -days 3650 -subj "/CN=misconception-tutor" \
    -keyout /etc/nginx/tutor/key.pem -out /etc/nginx/tutor/cert.pem
fi
cat > /etc/nginx/sites-available/tutor <<'EOF'
server {
    listen 443 ssl;
    ssl_certificate     /etc/nginx/tutor/cert.pem;
    ssl_certificate_key /etc/nginx/tutor/key.pem;
    client_max_body_size 2m;
    proxy_read_timeout 600s;
    proxy_buffering off;

    # Tutor requests: logged to chat.log, which the idle timer uses as "last activity".
    location /v1/chat/ {
        access_log /var/log/nginx/chat.log;
        proxy_pass http://127.0.0.1:8080;
    }
    # The wake Lambda calls this when someone opens the tutor while the model is already up.
    location = /keepalive {
        access_log /var/log/nginx/chat.log;
        return 204;
    }
    location / {
        access_log off;
        proxy_pass http://127.0.0.1:8080;
    }
}
EOF
rm -f /etc/nginx/sites-enabled/default
ln -sf /etc/nginx/sites-available/tutor /etc/nginx/sites-enabled/tutor

# --- stop after IDLE_MINUTES without tutor requests ----------------------------------------
cat > "$APP/idle-stop.sh" <<EOF
#!/bin/bash
now=\$(date +%s)
last=\$(date -d "\$(uptime -s)" +%s)
if [ -f /var/log/nginx/chat.log ]; then
  m=\$(stat -c %Y /var/log/nginx/chat.log); [ "\$m" -gt "\$last" ] && last=\$m
fi
active=\$(ss -Htn state established '( sport = :443 )' | wc -l)
if [ "\$active" -eq 0 ] && [ \$((now - last)) -ge \$(($IDLE_MINUTES * 60)) ]; then
  logger "tutor-idle: no requests for $IDLE_MINUTES minutes, stopping the instance"
  shutdown -h now
fi
EOF
chmod 755 "$APP/idle-stop.sh"

cat > /etc/systemd/system/tutor-idle.service <<EOF
[Unit]
Description=Stop the instance when the tutor model is idle

[Service]
Type=oneshot
ExecStart=$APP/idle-stop.sh
EOF
cat > /etc/systemd/system/tutor-idle.timer <<'EOF'
[Unit]
Description=Check every minute whether the tutor model is idle

[Timer]
OnBootSec=5min
OnUnitActiveSec=1min

[Install]
WantedBy=timers.target
EOF

systemctl daemon-reload
systemctl enable --now tutor-llm.service nginx tutor-idle.timer
systemctl restart nginx
echo "tutor setup complete"
