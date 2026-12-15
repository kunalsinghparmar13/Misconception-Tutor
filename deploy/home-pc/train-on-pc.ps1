# Train the next adapters on this PC's GPU instead of Kaggle, then start the models again.
#
#   powershell -ExecutionPolicy Bypass -File deploy\home-pc\train-on-pc.ps1               # all three
#   powershell -ExecutionPolicy Bypass -File deploy\home-pc\train-on-pc.ps1 -Only debugger
#   powershell -ExecutionPolicy Bypass -File deploy\home-pc\train-on-pc.ps1 -Smoke        # 30-step check only
#
# Run it in an ADMINISTRATOR PowerShell (so it can stop the model servers). The app is offline while it runs:
# training needs the GPU memory the two model servers use.
#
# What it does, in order:
#   1. checks the training data folder, free disk space and the Python packages
#   2. stops both model servers
#   3. for each adapter: a 30-step trial run first (catches a broken setup in minutes, not hours), then the real run
#   4. copies each finished adapter into LLM\ (gemma-v4, humex-debugger-v2, humex-solver-v5) and deletes its
#      checkpoints and temporary files
#   5. ALWAYS starts the models again at the end, even if a run failed. New adapters load as extras ("v4",
#      "debugger2", "solver5"); the app keeps using the current ones until a new one passes the benchmark gate.
#
# Big files go to D: (C: is nearly full): data, checkpoints, the datasets cache and temp files.
# The training data comes from LLM/train/build_v4_data.py on the Mac (train_data_v4.zip, unzipped into -Data).

param(
    [ValidateSet("all", "gemma", "debugger", "solver")] [string]$Only = "all",
    [string]$Data = "D:\train\data",
    [string]$Work = "D:\train\out",
    [switch]$Smoke
)
$ErrorActionPreference = "Stop"
$Root = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
Set-Location $Root
$Python = (Resolve-Path ".venv\Scripts\python.exe").Path
$Logs = Join-Path $Work "logs"
New-Item -ItemType Directory -Force -Path $Work, $Logs, "D:\train\tmp", "D:\hf-datasets" | Out-Null

# ---------------------------------------------------------------------------------------------- checks
$jobs = [ordered]@{
    gemma    = @{ Script = "LLM\train\retrain_gemma.py"; Data = "gemma"; Out = "gemma-tutor-v4-*"; Dest = "LLM\gemma-v4"
                  Ckpt = "retrain_outputs"
                  Env = @{ VERSION = "v4"; EPOCHS = "1"; MAX_PER_FILE = "1500" } }
    debugger = @{ Script = "LLM\train\train_humex_debugger.py"; Data = "debugger"; Out = "humex-debugger2-*"
                  Dest = "LLM\humex-debugger-v2"; Ckpt = "debugger2_outputs"
                  Env = @{ ADAPTER_NAME = "debugger2"; INIT_ADAPTER = (Join-Path $Root "LLM\humex"); MAX_PER_FILE = "1500"
                           SKILL_FILES = "debug_bugs.jsonl,step_check.jsonl,debug_mathdial.jsonl,trace_steps.jsonl,repair_lines.jsonl,prm_steps.jsonl,planted_bugs.jsonl,logic_*.jsonl" } }
    solver   = @{ Script = "LLM\train\train_humex_debugger.py"; Data = "solver"; Out = "humex-solver5-*"
                  Dest = "LLM\humex-solver-v5"; Ckpt = "solver5_outputs"
                  Env = @{ ADAPTER_NAME = "solver5"; INIT_ADAPTER = (Join-Path $Root "LLM\humex"); MAX_PER_FILE = "1500"
                           SKILL_FILES = "aqua.jsonl,numina.jsonl,scaleor.jsonl,logic_*.jsonl" } }
}
$run = if ($Only -eq "all") { @($jobs.Keys) } else { @($Only) }

foreach ($name in $run) {
    $dir = Join-Path $Data $jobs[$name].Data
    if (-not (Get-ChildItem $dir -Filter *.jsonl -ErrorAction SilentlyContinue)) {
        throw "No training data in $dir. Unzip train_data_v4.zip into $Data first."
    }
}
if (-not (Test-Path "LLM\humex\adapter_model.safetensors")) { throw "LLM\humex (v4) is missing; run git lfs pull." }
$freeD = [math]::Round((Get-PSDrive D).Free / 1GB, 1)
$freeC = [math]::Round((Get-PSDrive C).Free / 1GB, 1)
Write-Host "Free space: C: $freeC GB, D: $freeD GB"
if ($freeD -lt 15) { throw "D: needs at least 15 GB free (has $freeD GB)." }
if ($freeC -lt 3) { throw "C: needs at least 3 GB free for the final adapters (has $freeC GB)." }
& $Python -c "import unsloth, trl, datasets, peft; print('training packages OK: trl', trl.__version__)"
if ($LASTEXITCODE -ne 0) {
    throw "Training packages missing. Run: .venv\Scripts\python.exe -m pip install trl datasets peft (then run this again)."
}

# ---------------------------------------------------------------------------------------------- train
# One line per step in status.txt, so progress can be read without the window: Get-Content D:\train\out\status.txt
$StatusFile = Join-Path $Work "status.txt"
function Set-Status($text) {
    $line = "{0}  {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm"), $text
    Add-Content -Path $StatusFile -Value $line
    Write-Host $line -ForegroundColor Cyan
}
function Invoke-Training($name, $job, [bool]$trial) {
    $env:KAGGLE_INPUT = Join-Path $Data $job.Data
    $env:KAGGLE_WORKING = $Work
    $env:HF_DATASETS_CACHE = "D:\hf-datasets"
    $env:TMP = "D:\train\tmp"; $env:TEMP = "D:\train\tmp"
    $env:NO_ZIP = "1"
    $env:SMOKE_TEST = if ($trial) { "1" } else { "0" }
    foreach ($k in $job.Env.Keys) { Set-Item "env:$k" $job.Env[$k] }
    Set-Status ("{0}: {1} started" -f $name, $(if ($trial) { "30-step trial" } else { "full training" }))
    $log = Join-Path $Logs ("{0}{1}.log" -f $name, $(if ($trial) { "-trial" } else { "" }))
    Write-Host ("`n=== {0}: {1} run started {2} (log: {3})" -f $name, $(if ($trial) { "30-step trial" } else { "full" }), (Get-Date -Format "HH:mm"), $log)
    # Python writes progress to stderr; Continue stops PowerShell treating that as an error. The exit code decides.
    $old = $ErrorActionPreference; $ErrorActionPreference = "Continue"
    & $Python $job.Script 2>&1 | Tee-Object -FilePath $log
    $code = $LASTEXITCODE; $ErrorActionPreference = $old
    foreach ($k in $job.Env.Keys) { Remove-Item "env:$k" -ErrorAction SilentlyContinue }   # next job starts clean
    if ($code -ne 0) { throw "$name $(if ($trial) {'trial'} else {'training'}) failed (exit $code). See $log" }
}

$done = @()
$failed = @()
& (Join-Path $PSScriptRoot "stop-models.ps1")
try {
    foreach ($name in $run) {
        $job = $jobs[$name]
        try {
            Invoke-Training $name $job $true                  # trial: setup, data, one evaluation and save work
            Get-ChildItem $Work -Directory -Filter $job.Out | Remove-Item -Recurse -Force   # trial output is not kept
            Remove-Item (Join-Path $Work $job.Ckpt) -Recurse -Force -ErrorAction SilentlyContinue
            if ($Smoke) { $done += "$name (trial only)"; continue }
            Invoke-Training $name $job $false
            $out = Get-ChildItem $Work -Directory -Filter $job.Out | Sort-Object LastWriteTime | Select-Object -Last 1
            if (-not $out -or -not (Test-Path (Join-Path $out.FullName "adapter_model.safetensors"))) {
                throw "$name finished but no adapter folder matching $($job.Out) was found in $Work."
            }
            if (Test-Path $job.Dest) { Remove-Item $job.Dest -Recurse -Force }
            New-Item -ItemType Directory -Force -Path $job.Dest | Out-Null
            Get-ChildItem $out.FullName -File | Copy-Item -Destination $job.Dest
            # A new adapter brings its own copy of the base model's 20-30 MB tokenizer.json; point it at the shared copy
            # instead (see LLM\tutor_agents\shared_tokenizer.py) so the repeat is never committed.
            & $Python LLM\tutor_agents\shared_tokenizer.py --dedupe
            Remove-Item (Join-Path $Work $job.Ckpt) -Recurse -Force -ErrorAction SilentlyContinue   # checkpoints, ~1-2 GB
            Set-Status "${name}: DONE -> $($job.Dest)"
            $done += $name
        } catch {
            # Checkpoints of a failed run are kept, so the cause can be checked; the next adapter still trains.
            Write-Warning $_.Exception.Message
            Set-Status "${name}: FAILED - $($_.Exception.Message)"
            $failed += $name
        }
    }
} finally {
    Remove-Item "D:\train\tmp\*" -Recurse -Force -ErrorAction SilentlyContinue
    Write-Host "`nStarting the models again..."
    & (Join-Path $PSScriptRoot "start-models.ps1")
}
Set-Status ("ALL FINISHED. Done: {0}. Failed: {1}." -f ($done -join ", "), $(if ($failed) { $failed -join ", " } else { "none" }))
if ($failed) { Write-Warning "Failed: $($failed -join ', '). Logs are in $Logs." ; exit 1 }
