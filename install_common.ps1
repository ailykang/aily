$RuntimeFiles = @('aily_config.py','aily_config.example.json','aily_launcher.pyw','aily_local_ai_v03.py',
    'aily_local_ai_v04.py','aily_index_v05.py','aily_tools_v07.py','aily_exec_v07.py','aily_orch_v08.py',
    'aily_agent_v09.py','group_chat_policy.py','float_chat/app.py','float_chat/engine.py','float_chat/computer_use.py',
    'float_chat/owner_totp.py','float_chat/room_tools.py','float_chat/delivery_status.py','float_chat/mobile_server.py','float_chat/run_float_chat.pyw','float_chat/run_float_chat.bat')

function Check-Native([string]$step) {
    if ($LASTEXITCODE -ne 0) { throw "$step (종료 코드 $LASTEXITCODE)" }
}

function Copy-AilyRuntime([string]$source, [string]$base, [string[]]$extra = @()) {
    foreach ($name in ($RuntimeFiles + $extra)) {
        $from = Join-Path $source $name
        $to = Join-Path $base $name
        if (!(Test-Path -LiteralPath $from -PathType Leaf)) { throw "설치 파일이 없습니다. 압축을 다시 풀어 주세요. ($name)" }
        if ([IO.Path]::GetFullPath($from) -ne [IO.Path]::GetFullPath($to)) {
            New-Item -ItemType Directory -Force -Path (Split-Path -Parent $to) | Out-Null
            Copy-Item -LiteralPath $from -Destination $to -Force
        }
    }
}

function Initialize-AilyKey([string]$python, [string]$source) {
    $keyFile = Join-Path $env:LOCALAPPDATA 'AILYLocalAI\api.key'
    & $python (Join-Path $source 'setup_helper.py') key $keyFile
    Check-Native '인증 키를 준비하지 못했습니다. 설치 권한과 기존 키 파일을 확인하세요.'
    $sid = [System.Security.Principal.WindowsIdentity]::GetCurrent().User.Value
    & icacls.exe $keyFile /inheritance:r /grant:r "*$($sid):F" | Out-Null
    Check-Native '인증 키의 접근 권한을 설정하지 못했습니다. 현재 계정의 파일 권한을 확인하세요.'
    return $keyFile
}
