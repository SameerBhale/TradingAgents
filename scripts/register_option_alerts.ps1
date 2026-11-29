# Schedules the intraday index-option alerts with Windows Task Scheduler (run once, in PowerShell).
# Separate from register_alerts.ps1 (swing / value); it does not touch those tasks.
#
#   1. Fill TA_GMAIL_USER / TA_GMAIL_APP_PASSWORD in the project's .env
#   2. tradingagents alerts test        (a test mail must arrive)
#   3. powershell -ExecutionPolicy Bypass -File scripts\register_option_alerts.ps1
#
# Creates one task (weekdays): TA-Options-Watch at 09:14, checks every 15 seconds until 15:30 and
# mails GET READY / BUY / SELL HALF / SELL REST / STOPLOSS / SQUARE OFF / CANCELLED. Mail is only sent
# during market hours; holidays send nothing (no data).
# Remove it with:  Unregister-ScheduledTask -TaskName TA-Options-Watch -Confirm:$false

$repo = Split-Path -Parent $PSScriptRoot
$python = (Get-Command python).Source
$days = @("Monday", "Tuesday", "Wednesday", "Thursday", "Friday")

$action = New-ScheduledTaskAction -Execute $python -Argument "-m cli.main options watch --every 15" -WorkingDirectory $repo
$trigger = New-ScheduledTaskTrigger -Weekly -DaysOfWeek $days -At "09:14"
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Hours 7)
Register-ScheduledTask -TaskName "TA-Options-Watch" -Action $action -Trigger $trigger -Settings $settings -Force | Out-Null
Write-Output "Registered TA-Options-Watch at 09:14 (weekdays): options watch --every 15"
