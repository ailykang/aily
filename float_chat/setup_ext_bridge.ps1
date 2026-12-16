<#
.SYNOPSIS
Register or remove the Windows logon auto-start task for AILY's External Agent API + Cloudflare Tunnel bridge.

.EXAMPLE
.\float_chat\setup_ext_bridge.ps1
.\float_chat\setup_ext_bridge.ps1 -TunnelConfig "$env:USERPROFILE\.cloudflared\config.yml" -Port 8771
.\float_chat\setup_ext_bridge.ps1 -Uninstall
#>
param(
    [int]$Port = 8771,
    [string]$TunnelConfig = "",
    [string]$CloudflaredPath = "",
    [string]$TaskName = "AILY-ExtChat-Bridge",
    [switch]$Uninstall
)

$ErrorActionPreference = "Stop"

if ($Uninstall) {
    $existing = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    if ($existing) {
        Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
        Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
        Write-Host "[OK] Removed scheduled task '$TaskName'."
    } else {
        Write-Host "[INFO] Scheduled task '$TaskName' does not exist."
    }
    exit 0
}

$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$bridgeScript = Join-Path $scriptDir "run_ext_bridge.pyw"
if (-not (Test-Path $bridgeScript)) {
    throw "Bridge script not found: $bridgeScript"
}

$pywCmd = Get-Command pythonw.exe -ErrorAction SilentlyContinue
if (-not $pywCmd) {
    throw "pythonw.exe was not found on PATH. Install Python 3.12+ first."
}

$argParts = @("`"$bridgeScript`"", "--port", "$Port")
if ($TunnelConfig) {
    $argParts += @("--tunnel-config", "`"$TunnelConfig`"")
}
if ($CloudflaredPath) {
    $argParts += @("--cloudflared", "`"$CloudflaredPath`"")
}
$argLine = $argParts -join " "

$action = New-ScheduledTaskAction -Execute $pywCmd.Source -Argument $argLine -WorkingDirectory $scriptDir
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit (New-TimeSpan -Seconds 0) `
    -RestartCount 3 `
    -RestartInterval (New-TimeSpan -Minutes 1) `
    -MultipleInstances IgnoreNew

Register-ScheduledTask `
    -TaskName $TaskName `
    -Action $action `
    -Trigger $trigger `
    -Settings $settings `
    -Description "AILY External Agent API + Cloudflare Tunnel auto-start and watchdog" `
    -Force | Out-Null

Start-ScheduledTask -TaskName $TaskName
Write-Host "[OK] Registered and started scheduled task '$TaskName' (port=$Port)."
Write-Host "     It starts automatically on Windows logon, stops on shutdown, and auto-restarts on failure."
Write-Host "     To remove: .\float_chat\setup_ext_bridge.ps1 -Uninstall"
