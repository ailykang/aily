param(
    [switch]$NoAutoStart,
    [string]$InstallDir = $PSScriptRoot,
    [ValidatePattern('^(?:[A-Za-z0-9][A-Za-z0-9_.-]*@)?[A-Za-z0-9][A-Za-z0-9_.-]*$')]
    [string]$MacTarget
)
$ErrorActionPreference = 'Stop'
$base = [IO.Path]::GetFullPath($InstallDir)
$source = $PSScriptRoot
$stamp = (Get-Date -Format 'yyyyMMdd-HHmmss') + '-' + [Guid]::NewGuid().ToString('N').Substring(0,8)
$backup = Join-Path $base "backup-v04-$stamp"
$remoteDir = "local-ai/v04-runtime-$stamp"
function Check-Native([string]$step) { if ($LASTEXITCODE -ne 0) { throw "$step failed (exit $LASTEXITCODE)." } }
New-Item -ItemType Directory -Force -Path $base | Out-Null
$runtime = @('aily_config.py','aily_config.example.json','aily_launcher.pyw','aily_local_ai_v03.py',
    'aily_local_ai_v04.py','aily_index_v05.py','aily_tools_v07.py','aily_exec_v07.py','aily_orch_v08.py',
    'aily_agent_v09.py','float_chat/app.py','float_chat/engine.py','float_chat/computer_use.py',
    'float_chat/mobile_server.py','float_chat/run_float_chat.pyw','float_chat/run_float_chat.bat')
foreach ($name in ($runtime + @('mac_gateway_v04.py','install_mac_v04.sh','setup_helper.py'))) {
    if (!(Test-Path -LiteralPath (Join-Path $source $name))) { throw "Missing package file: $name" }
}
$python = (& python -c 'import sys; print(sys.executable)').Trim(); Check-Native 'Python check'
$pythonw = Join-Path (Split-Path -Parent $python) 'pythonw.exe'
if (!(Test-Path -LiteralPath $pythonw)) { throw 'pythonw.exe missing.' }
if ($MacTarget -and (!(Get-Command ssh -ErrorAction SilentlyContinue) -or !(Get-Command scp -ErrorAction SilentlyContinue))) { throw 'Windows OpenSSH client missing.' }
# Stop only an AILY listener, never arbitrary processes. Close manually started v0.3 first if unsure.
$listener = @(Get-NetTCPConnection -LocalPort 8765 -State Listen -ErrorAction SilentlyContinue)
foreach ($l in $listener) {
    $p = Get-CimInstance Win32_Process -Filter "ProcessId=$($l.OwningProcess)"
    if (!$p -or $p.Name -notmatch '^python(w)?\.exe$' -or $p.CommandLine -notmatch '(?i)aily_local_ai_v0[234]\.py(?:"|\s|$)') { throw 'Port 8765 used by an unrecognized process. Stop it manually.' }
}
if ($listener.Count) {
    Write-Host 'Existing AILY program will be stopped. Close any active analysis before continuing.'
    if ((Read-Host 'Type YES to stop the existing AILY app') -cne 'YES') { throw 'Cancelled. No changes to the app.' }
    $listener.OwningProcess | Sort-Object -Unique | ForEach-Object { Stop-Process -Id $_ -ErrorAction Stop }
    Start-Sleep -Seconds 1
}
New-Item -ItemType Directory -Path $backup | Out-Null
foreach ($name in $runtime) {
    $old = Join-Path $base $name
    if (Test-Path -LiteralPath $old) {
        $to = Join-Path $backup $name
        New-Item -ItemType Directory -Force -Path (Split-Path -Parent $to) | Out-Null
        Copy-Item -LiteralPath $old -Destination $to
    }
}
$db = Join-Path $base 'aily_workspace.sqlite3'
if (Test-Path -LiteralPath $db) {
    & $python (Join-Path $source 'setup_helper.py') backup $db (Join-Path $backup 'aily_workspace.sqlite3')
    Check-Native 'Database backup'
}
$desktop = [Environment]::GetFolderPath('DesktopDirectory')
$startup = [Environment]::GetFolderPath('Startup')
foreach ($item in @(@($desktop,'desktop.lnk'),@($startup,'startup.lnk'))) {
    $shortcut = Join-Path $item[0] 'AILY Local AI.lnk'
    if (Test-Path -LiteralPath $shortcut) { Copy-Item -LiteralPath $shortcut -Destination (Join-Path $backup $item[1]) }
}
# API key remains outside the workspace; never echoed or placed on command line.
$keyDir = Join-Path $env:LOCALAPPDATA 'AILYLocalAI'
$keyFile = Join-Path $keyDir 'api.key'
New-Item -ItemType Directory -Force -Path $keyDir | Out-Null
& $python (Join-Path $source 'setup_helper.py') key $keyFile
Check-Native 'API key setup'
$sid = [System.Security.Principal.WindowsIdentity]::GetCurrent().User.Value
& icacls.exe $keyFile /inheritance:r /grant:r "*${sid}:F" | Out-Null
Check-Native 'Key ACL'
if ($MacTarget) {
    $account = if ($MacTarget.Contains('@')) { $MacTarget.Split('@')[0] } else { '' }
    $accountArg = if ($account) { " --account '$account'" } else { '' }
    Write-Host 'Installing Mac gateway over SSH.'
    & ssh $MacTarget "umask 077; mkdir -p '$remoteDir'; chmod 700 '$remoteDir'"; Check-Native 'Mac runtime directory'
    & scp (Join-Path $source 'mac_gateway_v04.py') (Join-Path $source 'install_mac_v04.sh') $keyFile "$($MacTarget):~/$remoteDir/"
    Check-Native 'Mac upload'
    & ssh $MacTarget "bash '$remoteDir/install_mac_v04.sh'$accountArg"; Check-Native 'Mac install'
    Write-Host "Mac gateway ready. For Windows access: ssh -N -L 127.0.0.1:8080:127.0.0.1:8080 $MacTarget"
}
foreach ($name in $runtime) {
    $from = Join-Path $source $name
    $to = Join-Path $base $name
    if ([IO.Path]::GetFullPath($from) -ne [IO.Path]::GetFullPath($to)) {
        New-Item -ItemType Directory -Force -Path (Split-Path -Parent $to) | Out-Null
        Copy-Item -LiteralPath $from -Destination $to -Force
    }
}
& $python -m py_compile (Join-Path $base 'aily_local_ai_v04.py') (Join-Path $base 'aily_launcher.pyw'); Check-Native 'Python syntax check'
$ws = New-Object -ComObject WScript.Shell
function Make-Shortcut([string]$folder,[string]$arguments) {
    $path = Join-Path $folder 'AILY Local AI.lnk'
    if (Test-Path -LiteralPath $path) {
        $existing=$ws.CreateShortcut($path)
        if ($existing.Arguments -like '*aily_launcher.pyw*' -and $existing.WorkingDirectory -eq $base) { return }
        Write-Host "Existing custom shortcut preserved: $path"
        $path=Join-Path $folder 'AILY Local AI v0.4.lnk'
    }
    $s=$ws.CreateShortcut($path); $s.TargetPath=$pythonw; $s.Arguments='"'+(Join-Path $base 'aily_launcher.pyw')+'"'+$arguments; $s.WorkingDirectory=$base; $s.Description='AILY Local AI workspace'; $s.Save()
}
Make-Shortcut $desktop ''
if (!$NoAutoStart) { Make-Shortcut $startup ' --background' }
Write-Host "Windows backup: $backup"
Write-Host 'Install complete. Opening AILY v0.4.'
Start-Process -FilePath $pythonw -ArgumentList ('"'+(Join-Path $base 'aily_launcher.pyw')+'"') -WorkingDirectory $base
