# Start both fine-tuned models on this Windows GPU PC, each in its own window, restarting itself if it crashes.
#
#   cd <Misconception-Tutor folder>
#   git pull
#   powershell -ExecutionPolicy Bypass -File deploy\home-pc\start-models.ps1
#
# The first time it asks for the two tokens (the same values as LLM_BACKEND_TOKEN and HUMEX_MODEL_TOKEN in the app's
# .env) and saves them in deploy\home-pc\tokens.local, which git ignores. Later runs reuse them.
#
#   Gemma-4 E4B + LLM\        main tutor   port 8001
#   Qwen3.5-4B  + LLM\humex   Humo         port 8002
$ErrorActionPreference = "Stop"
$Root = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
Set-Location $Root
$TokenFile = Join-Path $PSScriptRoot "tokens.local"

# ---------------------------------------------------------------- tokens
if (-not (Test-Path $TokenFile)) {
    $g = Read-Host "Gemma token (LLM_BACKEND_TOKEN in the app's .env)"
    $h = Read-Host "Humex token (HUMEX_MODEL_TOKEN in the app's .env)"
    Set-Content -Path $TokenFile -Value "GEMMA_TOKEN=$g`nHUMEX_TOKEN=$h"
}
$tokens = @{}
Get-Content $TokenFile | ForEach-Object { if ($_ -match '^\s*(\w+)\s*=\s*(.+?)\s*$') { $tokens[$Matches[1]] = $Matches[2] } }
if (-not $tokens.GEMMA_TOKEN -or -not $tokens.HUMEX_TOKEN) { throw "Missing GEMMA_TOKEN or HUMEX_TOKEN in $TokenFile" }

# ---------------------------------------------------------------- python
$Python = @(".venv\Scripts\python.exe", ".venv-serve\Scripts\python.exe", "venv\Scripts\python.exe") |
    Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $Python) { $Python = "python" }
$Python = if ($Python -eq "python") { "python" } else { (Resolve-Path $Python).Path }
Write-Host "Using Python: $Python"

# ---------------------------------------------------------------- stop old servers on these ports
foreach ($port in 8001, 8002) {
    Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue |
        ForEach-Object { Stop-Process -Id $_.OwningProcess -Force -ErrorAction SilentlyContinue }
}

# ---------------------------------------------------------------- start one model in its own window, with a restart loop
function Start-Model($Title, $Adapter, $Port, $Name, $Token, $Extra = "") {
    $cmd = @"
`$Host.UI.RawUI.WindowTitle = '$Title (port $Port)'
Set-Location '$Root'
`$env:LLM_ADAPTER_PATH = '$Adapter'
`$env:PORT = '$Port'
`$env:LLM_MODEL_NAME = '$Name'
`$env:MODEL_SERVER_TOKEN = '$Token'
`$env:LLM_LOAD_4BIT = '1'
`$env:LLM_EXTRA_ADAPTERS = '$Extra'
`$env:MODEL_MAX_QUEUE = '3'
`$env:PYTHONUNBUFFERED = '1'
while (`$true) {
    & '$Python' LLM\serve\model_server.py
    Write-Host "`n$Title stopped (exit code `$LASTEXITCODE). Restarting in 10 seconds... (close this window to stop it)" -ForegroundColor Yellow
    Start-Sleep 10
}
"@
    Start-Process powershell -ArgumentList "-NoExit", "-Command", $cmd | Out-Null
}

function Wait-Ready($Port, $Title) {
    Write-Host "Waiting for $Title to load on port $Port (first start can take a few minutes)..."
    for ($i = 0; $i -lt 180; $i++) {
        try {
            $h = Invoke-RestMethod "http://127.0.0.1:$Port/health" -TimeoutSec 5
            if ($h.model_loaded) {
                $where = if ($h.device) { " on $($h.device) $($h.gpu)" } else { "" }
                Write-Host "  $Title ready$where" -ForegroundColor Green
                return
            }
        } catch { }
        Start-Sleep 10
    }
    Write-Warning "$Title did not report ready after 30 minutes. Check its window."
}

# Load one model at a time so they do not fight over GPU memory while loading.
Start-Model "Gemma main tutor" "LLM" 8001 "misconception-tutor-gemma4-e4b" $tokens.GEMMA_TOKEN
Wait-Ready 8001 "Gemma"
# v6 is Humo's coach voice; v4 ("solver") is loaded next to it on the same base for reasoning and reviewing
# (HUMEX_REVIEW_ADAPTER=solver in the app's .env).
Start-Model "Humex Humo" "LLM\humex-v6" 8002 "humex-qwen35-4b" $tokens.HUMEX_TOKEN "solver=LLM\humex"
Wait-Ready 8002 "Humex"

# Let the Mac reach both ports over Tailscale / the LAN (needs an Administrator window; skipped otherwise).
try {
    if (-not (Get-NetFirewallRule -DisplayName "Misconception-Tutor models" -ErrorAction SilentlyContinue)) {
        New-NetFirewallRule -DisplayName "Misconception-Tutor models" -Direction Inbound -Protocol TCP -LocalPort 8001,8002 -Action Allow | Out-Null
    }
} catch { Write-Host "(Firewall rule not changed: run as Administrator if the Mac cannot connect.)" }

Write-Host "`nBoth models are running. Leave the two windows open. Close this one if you like."
