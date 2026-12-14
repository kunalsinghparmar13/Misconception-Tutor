Set-Location $PSScriptRoot
Get-Content .env | Where-Object { $_ -match '^\s*[^#\s].*=' } | ForEach-Object {
  $k,$v = $_ -split '=',2
  [Environment]::SetEnvironmentVariable($k.Trim(), $v.Trim(), 'Process')
}
$py   = "$PSScriptRoot\.venv\Scripts\python.exe"
$logs = "$PSScriptRoot\logs"
New-Item -ItemType Directory -Force $logs | Out-Null
$svc = @{}

function Healthy($port) {
  try { [bool](Invoke-RestMethod "http://127.0.0.1:$port/health" -TimeoutSec 5).model_loaded } catch { $false }
}
function Launch($name, $argList, $wd) {
  if ($svc[$name] -and -not $svc[$name].proc.HasExited) {
    Stop-Process -Id $svc[$name].proc.Id -Force -ErrorAction SilentlyContinue
  }
  $p = Start-Process $py -ArgumentList $argList -WorkingDirectory $wd -WindowStyle Hidden -PassThru `
       -RedirectStandardOutput "$logs\$name.out.log" -RedirectStandardError "$logs\$name.err.log"
  $svc[$name] = @{ proc = $p; at = Get-Date }
}
function ModelNeedsStart($name, $port) {
  $s = $svc[$name]
  if (-not $s) { return -not (Healthy $port) }
  if ($s.proc.HasExited) { return $true }
  if (Healthy $port) { return $false }
  return ((Get-Date) - $s.at).TotalMinutes -gt 15   # still loading? give it 15 min
}
function StartModel($name, $port, $token, $adapter) {
  $env:MODEL_SERVER_TOKEN = $token
  $env:LLM_ADAPTER_PATH   = $adapter
  $env:PORT               = "$port"
  Launch $name @("-m","serve.model_server") "$PSScriptRoot\LLM"
  Remove-Item Env:PORT, Env:LLM_ADAPTER_PATH, Env:MODEL_SERVER_TOKEN
}
function AppNeedsStart {
  $s = $svc['app']
  if (-not $s) { return -not (Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue) }
  return $s.proc.HasExited
}

while ($true) {
  if (ModelNeedsStart 'tutor' 8001) { StartModel 'tutor' 8001 $env:LLM_BACKEND_TOKEN "$PSScriptRoot\LLM" }
  if ((Healthy 8001) -and (ModelNeedsStart 'humo' 8002)) { StartModel 'humo' 8002 $env:HUMEX_MODEL_TOKEN "$PSScriptRoot\LLM\humex-v6" }
  if (AppNeedsStart) {
    $env:PYTHONPATH = "src;.;LLM"
    Launch 'app' @("-m","backend.api") $PSScriptRoot
  }
  Start-Sleep -Seconds 30
}
