# Stop both model servers started by start-models.ps1 (background or visible), including restart loops left
# over from an older start.
#   powershell -ExecutionPolicy Bypass -File deploy\home-pc\stop-models.ps1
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
Write-Host "Models stopped."
