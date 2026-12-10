# Start both models automatically every time this Windows user signs in (hidden, in the background).
#   powershell -ExecutionPolicy Bypass -File deploy\home-pc\install-autostart.ps1            # turn on
#   powershell -ExecutionPolicy Bypass -File deploy\home-pc\install-autostart.ps1 -Remove    # turn off
# Run it as the user who owns the repo folder (not Admin), so git and the models run as one user.
param([switch]$Remove)
$Name = "Misconception-Tutor models"
if ($Remove) {
    Unregister-ScheduledTask -TaskName $Name -Confirm:$false -ErrorAction SilentlyContinue
    Write-Host "Auto-start removed."
    return
}
$Script = Join-Path $PSScriptRoot "start-models.ps1"
$Action = New-ScheduledTaskAction -Execute "powershell.exe" `
    -Argument "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$Script`""
$Trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$Settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) -AllowStartIfOnBatteries
Register-ScheduledTask -TaskName $Name -Action $Action -Trigger $Trigger -Settings $Settings -Force | Out-Null
Write-Host "Auto-start on: both models start in the background each time $env:USERNAME signs in."
