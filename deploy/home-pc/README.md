# Host both models on your own GPU PC

This runs the two fine-tuned models on your PC's NVIDIA GPU, all the time, and gives each one a fixed HTTPS address
that the app calls. Your Mac and Kaggle are not needed once it is set up.

| Service | Model | Adapter | Port on the PC | Public address | App setting |
|---|---|---|---|---|---|
| `tutor-qwen` | Qwen3.5-4B (Humex / Humo) | `LLM/humex` | 8001 | `https://<pc>.<tailnet>.ts.net` | `HUMEX_MODEL_URL`, `HUMEX_MODEL_TOKEN` |
| `tutor-gemma` | Gemma-4 E4B (main tutor) | `LLM/` | 8002 | `https://<pc>.<tailnet>.ts.net:8443` | `LLM_BACKEND_URL`, `LLM_BACKEND_TOKEN` |

How it fits together:

```
app (backend/api.py)  --HTTPS + token-->  Tailscale Funnel  -->  PC: WSL2 Ubuntu
                                                                  ├─ tutor-qwen  :8001  (systemd, GPU)
                                                                  └─ tutor-gemma :8002  (systemd, GPU)
```

## What the PC needs

- An NVIDIA GPU with **12 GB or more** for both models together (each takes about 4 to 6 GB in 4-bit). With 8 GB,
  run one model (`MODELS=qwen`).
- Windows 10/11 with an up-to-date NVIDIA driver, or Ubuntu 22.04/24.04.
- About 40 GB of free disk space for Python packages and the two base models.

## Steps

**1. Windows part (skip on a Linux PC).** In PowerShell **as Administrator**, from this folder:

```powershell
Set-ExecutionPolicy -Scope Process Bypass; .\windows-setup.ps1
```

It installs Ubuntu 24.04 in WSL2, keeps it running in the background after you log in, and turns off sleep. The
first run may ask you to restart and to create an Ubuntu user. If it does, run it again afterwards.

**2. Ubuntu part.** Open "Ubuntu 24.04" and run:

```bash
sudo apt-get update && sudo apt-get install -y git git-lfs
GIT_LFS_SKIP_SMUDGE=1 git clone https://github.com/kunalsinghparmar13/Misconception-Tutor.git ~/Misconception-Tutor
bash ~/Misconception-Tutor/deploy/home-pc/setup.sh
```

The script:
1. Checks the GPU.
2. Downloads only the two adapters. It skips the old checkpoints, which are several GB.
3. Installs torch and Unsloth.
4. Creates the two services and starts them one at a time.
5. Asks you to sign in to Tailscale once, using a link it prints.
6. Prints four lines for the app.

On the first run it downloads the base models, which takes about 20 to 40 minutes in total.

**3. Point the app at the PC.** Put the four printed lines in the app's `.env` file on whatever machine runs the app,
then restart the app:

```
HUMEX_MODEL_URL=https://<pc>.<tailnet>.ts.net
HUMEX_MODEL_TOKEN=...
LLM_BACKEND_URL=https://<pc>.<tailnet>.ts.net:8443
LLM_BACKEND_TOKEN=...
```

`.env` is git-ignored, so the tokens never reach GitHub. Anyone without a token gets `401 Unauthorized`.

## Windows without WSL (plain PowerShell)

If the models run directly in Windows, start both with one command from the project folder:

```powershell
git pull
powershell -ExecutionPolicy Bypass -File deploy\home-pc\start-models.ps1
```

The first run asks for the two tokens (the same values as `LLM_BACKEND_TOKEN` and `HUMEX_MODEL_TOKEN` in the app's
`.env`) and saves them in `deploy\home-pc\tokens.local`, which git ignores. It stops any old servers on ports 8001 and
8002, starts Gemma and waits until it has loaded, then starts Humex. Each model runs in its own window, and that window
restarts the model by itself if it ever crashes. Leave both windows open.

## Everyday use

```bash
bash ~/Misconception-Tutor/deploy/home-pc/status.sh     # both services, health, public address, GPU memory
journalctl -u tutor-qwen -f                             # live log (or tutor-gemma)
sudo systemctl restart tutor-qwen                       # restart one model
```

- **Update after a new push:** run `setup.sh` again. It pulls the code, keeps the same tokens and restarts the services.
- **Use the v6 Qwen adapter instead of v4:** `QWEN_ADAPTER=LLM/humex-v6 bash setup.sh`.
- **Only one model:** `MODELS=qwen bash setup.sh` (or `gemma`).
- **Remote Desktop:** close the window with the X (disconnect), do not "Sign out". The models keep running while
  you are disconnected.

## Troubleshooting

| What you see | Fix |
|---|---|
| `torch cannot see the GPU` | Update the Windows NVIDIA driver, then run `wsl --shutdown` in PowerShell and try again. |
| A service keeps restarting, with `CUDA out of memory` in the log | The GPU cannot hold both. Run `MODELS=qwen bash setup.sh` and `sudo systemctl disable --now tutor-gemma`. |
| The app says the tutor is offline | Run `status.sh` on the PC. Check that the app's `.env` URL and token match what `setup.sh` printed. |
| Funnel asks to be enabled | Open the link it prints and allow Funnel for your tailnet (a one-time admin switch). |
