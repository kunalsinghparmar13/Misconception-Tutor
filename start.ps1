Set-Location $PSScriptRoot
Get-Content .env | Where-Object { $_ -match '^\s*[^#\s].*=' } | ForEach-Object {
  $k,$v = $_ -split '=',2
  [Environment]::SetEnvironmentVariable($k.Trim(), $v.Trim(), 'Process')
}
.\.venv\Scripts\Activate.ps1
$py = "$PSScriptRoot\.venv\Scripts\python.exe"

# Model 1: Gemma tutor on port 8001
$env:MODEL_SERVER_TOKEN = $env:LLM_BACKEND_TOKEN
$env:LLM_ADAPTER_PATH   = "$PSScriptRoot\LLM"
$env:PORT               = "8001"
Start-Process -FilePath $py -ArgumentList "-m","serve.model_server" -WorkingDirectory "$PSScriptRoot\LLM"

# Wait for model 1 to finish loading (up to about 10 minutes) before starting model 2
for ($i = 0; $i -lt 60; $i++) {
  try { if ((Invoke-RestMethod http://127.0.0.1:8001/health -TimeoutSec 3).model_loaded) { break } } catch {}
  Start-Sleep -Seconds 10
}

# Model 2: Humo (Qwen3.5-4B) on port 8002
$env:MODEL_SERVER_TOKEN = $env:HUMEX_MODEL_TOKEN
$env:LLM_ADAPTER_PATH   = "$PSScriptRoot\LLM\humex-v6"
$env:PORT               = "8002"
Start-Process -FilePath $py -ArgumentList "-m","serve.model_server" -WorkingDirectory "$PSScriptRoot\LLM"

# Clear these so the app does not inherit them (the app also reads PORT!)
Remove-Item Env:PORT, Env:LLM_ADAPTER_PATH, Env:MODEL_SERVER_TOKEN
$env:PYTHONPATH = "src;.;LLM"
python -m backend.api
