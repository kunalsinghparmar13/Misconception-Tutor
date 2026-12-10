# Stop both model servers started by start-models.ps1 (background or visible).
#   powershell -ExecutionPolicy Bypass -File deploy\home-pc\stop-models.ps1
$PidFile = Join-Path $PSScriptRoot "models.pids"
if (Test-Path $PidFile) {
    # the restart loops first, or they would start the servers again
    Get-Content $PidFile | ForEach-Object { Stop-Process -Id $_ -Force -ErrorAction SilentlyContinue }
    Remove-Item $PidFile
}
foreach ($port in 8001, 8002) {
    Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue |
        ForEach-Object { Stop-Process -Id $_.OwningProcess -Force -ErrorAction SilentlyContinue }
}
Write-Host "Models stopped."
