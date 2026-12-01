# Schedules the Saturday summary (Telegram, or Gmail) with Windows Task Scheduler (run once, in PowerShell).
#
#   powershell -ExecutionPolicy Bypass -File scripts\register_weekly.ps1
#
# Creates TA-Weekly: Saturdays 10:00 (or as soon as the PC is on after that), no console window:
#   tradingagents weekly  -> three messages: trade plan, swing & value results, options (put rule + expiry-day ORB).
# Remove with:  Unregister-ScheduledTask -TaskName TA-Weekly -Confirm:$false

$repo = Split-Path -Parent $PSScriptRoot
$python = (Get-Command python).Source
$pythonw = Join-Path (Split-Path $python) "pythonw.exe"
if (-not (Test-Path $pythonw)) { $pythonw = $python }
$launcher = Join-Path $repo "scripts/run_headless.py"

$action = New-ScheduledTaskAction -Execute $pythonw -Argument "`"$launcher`" weekly weekly" -WorkingDirectory $repo
$trigger = New-ScheduledTaskTrigger -Weekly -DaysOfWeek Saturday -At "10:00"
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Minutes 30) `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
Register-ScheduledTask -TaskName "TA-Weekly" -Action $action -Trigger $trigger -Settings $settings -Force | Out-Null
Write-Output "Registered TA-Weekly (Saturdays 10:00): tradingagents weekly"
