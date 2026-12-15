# Start both fine-tuned models on this Windows GPU PC in the background, each restarting itself if it crashes.
# They keep running after you close this terminal: there are no windows to close. Output goes to
# deploy\home-pc\logs\gemma.log and humex.log.
#
#   cd <Misconception-Tutor folder>
#   git pull
#   powershell -ExecutionPolicy Bypass -File deploy\home-pc\start-models.ps1            # background
#   powershell -ExecutionPolicy Bypass -File deploy\home-pc\start-models.ps1 -Visible   # old way: two windows
#   powershell -ExecutionPolicy Bypass -File deploy\home-pc\stop-models.ps1
#   powershell -ExecutionPolicy Bypass -File deploy\home-pc\install-autostart.ps1      # start at every sign-in
#
# The first time it asks for the two tokens (the same values as LLM_BACKEND_TOKEN and HUMEX_MODEL_TOKEN in the app's
# .env) and saves them in deploy\home-pc\tokens.local, which git ignores. Later runs reuse them.
#
#   Gemma-4 E4B + LLM\        main tutor   port 8001
#   Qwen3.5-4B  + LLM\humex   Humo         port 8002
param([switch]$Visible)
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

# ---------------------------------------------------------------- stop old servers (and their restart loops)
# Stop every model server and its restart loop. The saved ids (models.pids) are not enough: a loop from an older
# start, or one whose id file was lost, restarts Python 10 seconds after it is killed, with its OLD adapter list.
# So also find the loops and servers by their command line. Stopping a process started as Administrator needs an
# Administrator window; say so instead of failing silently.
function Stop-ModelServers {
    $PidFile = Join-Path $PSScriptRoot "models.pids"
    $ids = @()
    if (Test-Path $PidFile) { $ids += Get-Content $PidFile; Remove-Item $PidFile }
    $ids += Get-CimInstance Win32_Process -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandLine -and ($_.CommandLine -like '*run-800?.ps1*' -or $_.CommandLine -like '*model_server.py*') -and $_.ProcessId -ne $PID } |
        ForEach-Object { $_.ProcessId }
    foreach ($port in 8001, 8002) {
        $ids += Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue | ForEach-Object { $_.OwningProcess }
    }
    foreach ($id in ($ids | Where-Object { $_ } | Sort-Object -Unique)) {
        if (-not (Get-Process -Id $id -ErrorAction SilentlyContinue)) { continue }   # already gone
        # "Access is denied" also comes back as ProcessCommandException, so catch everything and report it.
        try { Stop-Process -Id $id -Force -ErrorAction Stop }
        catch { Write-Warning "Could not stop process $id ($($_.Exception.Message)). Run this in an Administrator PowerShell." }
    }
    Start-Sleep 2
    foreach ($port in 8001, 8002) {
        if (Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue) {
            throw "Port $port is still in use by an old model server. Open PowerShell as Administrator and run this again."
        }
    }
}
Stop-ModelServers
$PidFile = Join-Path $PSScriptRoot "models.pids"
$LogDir = Join-Path $PSScriptRoot "logs"
New-Item -ItemType Directory -Force $LogDir | Out-Null

# ---------------------------------------------------------------- start one model in its own window, with a restart loop
function Start-Model($Title, $Adapter, $Port, $Name, $Token, $Extra = "", $Log = "model.log", $Thinking = "") {
    $cmd = @"
`$Host.UI.RawUI.WindowTitle = '$Title (port $Port)'
Set-Location '$Root'
`$env:LLM_ADAPTER_PATH = '$Adapter'
`$env:PORT = '$Port'
`$env:LLM_MODEL_NAME = '$Name'
`$env:MODEL_SERVER_TOKEN = '$Token'
`$env:LLM_LOAD_4BIT = '1'
`$env:LLM_EXTRA_ADAPTERS = '$Extra'
`$env:LLM_THINKING_ADAPTERS = '$Thinking'
`$env:MODEL_MAX_QUEUE = '3'
`$env:PYTHONUNBUFFERED = '1'
`$log = '$LogDir\$Log'
while (`$true) {
    & '$Python' LLM\serve\model_server.py *>> `$log
    "`$(Get-Date -Format s) $Title stopped (exit code `$LASTEXITCODE). Restarting in 10 seconds..." | Add-Content `$log
    Start-Sleep 10
}
"@
    # Write the loop to its own script and run it with -File. Passing it inline with -Command breaks: Windows
    # PowerShell 5.1's Start-Process does not quote the argument, so its quotes and line breaks get mangled and the
    # hidden window fails before Python starts (and before anything reaches the log).
    $runner = Join-Path $LogDir "run-$Port.ps1"
    Set-Content -Path $runner -Value $cmd -Encoding UTF8
    if ($Visible) {
        $p = Start-Process powershell -ArgumentList "-NoProfile", "-ExecutionPolicy", "Bypass", "-NoExit", "-File", "`"$runner`"" -PassThru
    } else {
        # Hidden and detached: closing the terminal that ran this script does not stop it.
        $p = Start-Process powershell -ArgumentList "-NoProfile", "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden", "-File", "`"$runner`"" -WindowStyle Hidden -PassThru
    }
    Add-Content $PidFile $p.Id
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
    Write-Warning "$Title did not report ready after 30 minutes. Check deploy\home-pc\logs."
}

# Load one model at a time so they do not fight over GPU memory while loading.
# gemma-v2 passed the benchmark gate (41.1% -> 51.1% on 400 questions, 0% looping replies), so it is the main adapter.
# The old v1 adapter stays loaded as "v1" ("adapter": "v1" per request) for comparison and a quick rollback.
$gemmaExtra = "v1=LLM"
# Adapters that failed the gate (gemma-v3, gemma-v4, humex-debugger, humex-debugger-v2) are never routed to, so they
# load only for benchmarking: set SIKORA_LOAD_CANDIDATES=1 before running this script. Otherwise they stay on disk
# and use no GPU memory.
$loadCandidates = $env:SIKORA_LOAD_CANDIDATES -eq "1"
if ($loadCandidates -and (Test-Path (Join-Path $Root "LLM\gemma-v3\adapter_model.safetensors"))) { $gemmaExtra += ",v3=LLM\gemma-v3" }
if ($loadCandidates -and (Test-Path (Join-Path $Root "LLM\gemma-v4\adapter_model.safetensors"))) { $gemmaExtra += ",v4=LLM\gemma-v4" }
Start-Model "Gemma main tutor" "LLM\gemma-v2" 8001 "misconception-tutor-gemma4-e4b" $tokens.GEMMA_TOKEN $gemmaExtra "gemma.log"
Wait-Ready 8001 "Gemma"
# v6 is Humo's coach voice; "solver" is loaded next to it on the same base for reasoning, reviewing and code
# (HUMEX_REVIEW_ADAPTER / TUTOR_CODE_ADAPTER default to "solver" in the app).
# "solver" is v5 (LLM\humex-solver-v5) when it is on this PC: 57.9% vs 54.2% for v4 on the 400-question benchmark,
# both with thinking on. v4 stays loaded as "solver4" so it can be switched back without retraining.
# Both always think before they answer (LLM_THINKING_ADAPTERS): thinking is worth +8-10 points.
# Humo's spoken coach (v6, the main adapter) does not, so spoken replies stay fast.
# "debugger" (tracing code, finding the bug line, the first wrong maths step) is a separate adapter trained from a
# copy of v4, so v4 itself never changes. Nothing routes to "debugger" until it passes the gate, so it loads only
# with SIKORA_LOAD_CANDIDATES=1.
if (Test-Path (Join-Path $Root "LLM\humex-solver-v5\adapter_model.safetensors")) {
    $humexExtra = "solver=LLM\humex-solver-v5,solver4=LLM\humex"
} else {
    $humexExtra = "solver=LLM\humex"
}
if ($loadCandidates -and (Test-Path (Join-Path $Root "LLM\humex-debugger\adapter_model.safetensors"))) { $humexExtra += ",debugger=LLM\humex-debugger" }
if ($loadCandidates -and (Test-Path (Join-Path $Root "LLM\humex-debugger-v2\adapter_model.safetensors"))) { $humexExtra += ",debugger2=LLM\humex-debugger-v2" }
Start-Model "Humex Humo" "LLM\humex-v6" 8002 "humex-qwen35-4b" $tokens.HUMEX_TOKEN $humexExtra "humex.log" "solver,solver4"
Wait-Ready 8002 "Humex"

# Let the Mac reach both ports over Tailscale / the LAN (needs an Administrator window; skipped otherwise).
try {
    if (-not (Get-NetFirewallRule -DisplayName "Misconception-Tutor models" -ErrorAction SilentlyContinue)) {
        New-NetFirewallRule -DisplayName "Misconception-Tutor models" -Direction Inbound -Protocol TCP -LocalPort 8001,8002 -Action Allow | Out-Null
    }
} catch { Write-Host "(Firewall rule not changed: run as Administrator if the Mac cannot connect.)" }

if ($Visible) { Write-Host "`nBoth models are running. Leave the two windows open." }
else { Write-Host "`nBoth models are running in the background. You can close this terminal. Stop them with stop-models.ps1." }
