# Run once in Windows PowerShell **as Administrator** on the GPU PC.
# Installs Ubuntu (WSL2), keeps it running in the background after you log in, and stops the PC from sleeping,
# so the two model services in Ubuntu stay online.
#
#   Set-ExecutionPolicy -Scope Process Bypass; .\windows-setup.ps1
$ErrorActionPreference = "Stop"
$Distro = "Ubuntu-24.04"

# 1. NVIDIA driver: WSL2 uses the normal Windows driver, nothing to install inside Ubuntu.
if (-not (Get-Command nvidia-smi -ErrorAction SilentlyContinue)) {
    Write-Warning "nvidia-smi not found. Install the latest NVIDIA Game Ready / Studio driver first."
}

# 2. WSL2 + Ubuntu
$installed = (wsl.exe -l -q) -replace "`0", "" | Where-Object { $_ -eq $Distro }
if (-not $installed) {
    wsl.exe --install -d $Distro
    Write-Host "Ubuntu installed. Restart Windows if asked, open 'Ubuntu 24.04' once to create your user, then run this script again."
    exit 0
}
wsl.exe --update

# 3. Do not let the WSL VM shut down when no terminal is open.
$wslconfig = Join-Path $env:USERPROFILE ".wslconfig"
if (-not (Test-Path $wslconfig) -or -not (Select-String -Path $wslconfig -Pattern "vmIdleTimeout" -Quiet)) {
    Add-Content $wslconfig "`n[wsl2]`nvmIdleTimeout=-1`n"
}

# 4. Start Ubuntu in the background at logon and keep it alive (systemd then starts both model services).
$action  = New-ScheduledTaskAction -Execute "wsl.exe" -Argument "-d $Distro --exec /bin/sleep infinity"
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit 0 -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -Hidden
Register-ScheduledTask -TaskName "Misconception-Tutor models" -Action $action -Trigger $trigger -Settings $settings -RunLevel Limited -Force | Out-Null
Start-ScheduledTask -TaskName "Misconception-Tutor models"

# 5. Never sleep on AC power (a sleeping PC cannot answer the app).
powercfg /change standby-timeout-ac 0
powercfg /change hibernate-timeout-ac 0

Write-Host ""
Write-Host "Windows part done. Now open 'Ubuntu 24.04' and run:"
Write-Host "  sudo apt-get update && sudo apt-get install -y git git-lfs"
Write-Host "  GIT_LFS_SKIP_SMUDGE=1 git clone https://github.com/kunalsinghparmar13/Misconception-Tutor.git ~/Misconception-Tutor"
Write-Host "  bash ~/Misconception-Tutor/deploy/home-pc/setup.sh"
Write-Host ""
Write-Host "Remote Desktop tip: close the window with the X (disconnect). Do not 'Sign out', or the models stop until you log in again."
