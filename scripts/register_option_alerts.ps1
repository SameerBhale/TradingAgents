# Schedules the intraday index-option alerts with Windows Task Scheduler (run once, in PowerShell).
# Separate from register_alerts.ps1 (swing / value); it does not touch those tasks.
#
#   1. Telegram (default): TA_TELEGRAM_BOT_TOKEN and TA_TELEGRAM_CHAT_ID in the project's .env
#      (or Gmail: TA_GMAIL_USER / TA_GMAIL_APP_PASSWORD, with TA_OPTIONS_ALERTS=email)
#   2. tradingagents options alert-test   (a test alert must arrive)
#   3. powershell -ExecutionPolicy Bypass -File scripts\register_option_alerts.ps1
#
# PAPER MODE since 2026-12-16 (user): --silent records every signal and outcome, sends nothing.
# For live Telegram alerts again, drop --silent below and re-run this script.
#
# Creates two tasks (no console windows, run on battery too):
#   TA-Options-Watch  weekdays 09:14: the main put rule only (algo desk D-004; the pullback15 rule stays off
#                     unless TA_OPTIONS_PULLBACK15=1). Checks every 15 seconds until 15:30: GET READY / BUY /
#                     SELL HALF / SELL REST / STOPLOSS / SQUARE OFF / CANCELLED, plus the 12:00 update.
#   TA-Options-Bot    at logon, always on: message the bot anything ("hi") for the system status.
# Logs: ~/.tradingagents/options/watch.log and bot.log
# Remove with:  Unregister-ScheduledTask -TaskName TA-Options-* -Confirm:$false

$repo = Split-Path -Parent $PSScriptRoot
$python = (Get-Command python).Source
$days = @("Monday", "Tuesday", "Wednesday", "Thursday", "Friday")
$pythonw = Join-Path (Split-Path $python) "pythonw.exe"      # no console window to close by accident
if (-not (Test-Path $pythonw)) { $pythonw = $python }
$launcher = Join-Path $repo "scripts/run_headless.py"

$action = New-ScheduledTaskAction -Execute $pythonw -Argument "`"$launcher`" watch options watch --every 15 --silent" -WorkingDirectory $repo
$trigger = New-ScheduledTaskTrigger -Weekly -DaysOfWeek $days -At "09:14"
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Hours 7) `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
Register-ScheduledTask -TaskName "TA-Options-Watch" -Action $action -Trigger $trigger -Settings $settings -Force | Out-Null
Write-Output "Registered TA-Options-Watch at 09:14 (weekdays): options watch --every 15 --silent (paper, no alerts)"

$botAction = New-ScheduledTaskAction -Execute $pythonw -Argument "`"$launcher`" bot options bot" -WorkingDirectory $repo
$botTrigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$botSettings = New-ScheduledTaskSettingsSet -StartWhenAvailable -ExecutionTimeLimit ([TimeSpan]::Zero) `
    -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
Register-ScheduledTask -TaskName "TA-Options-Bot" -Action $botAction -Trigger $botTrigger -Settings $botSettings -Force | Out-Null
Start-ScheduledTask -TaskName "TA-Options-Bot"
Write-Output "Registered and started TA-Options-Bot (at logon, always on): message your bot 'hi'"
