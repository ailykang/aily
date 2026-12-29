param(
    [string]$InstallDir = (Join-Path $env:LOCALAPPDATA 'AILY'),
    [switch]$Uninstall
)

# RAM/VRAM은 GiB, 파일 크기는 다운로드 전에 Hugging Face 저장소의 파일 정보에서 읽습니다.
$RecommendedModels = @(
    @{ Ram = 24; Vram = 8; Label = 'Qwen3 30B-A3B Q4_K_M (MoE)'; Repo = 'Qwen/Qwen3-30B-A3B-GGUF'; Stem = 'Qwen3-30B-A3B-Q4_K_M' }
    @{ Ram = 16; Vram = 0; Label = 'Qwen3 4B Instruct Q4_K_M'; Repo = 'unsloth/Qwen3-4B-Instruct-2507-GGUF'; Stem = 'Qwen3-4B-Instruct-2507-Q4_K_M' }
    @{ Ram = 0; Vram = 0; Label = 'Qwen3 1.7B Q8_0'; Repo = 'Qwen/Qwen3-1.7B-GGUF'; Stem = 'Qwen3-1.7B-Q8_0' }
)

function Select-RecommendedModel([double]$RamGiB, [double]$VramGiB) {
    $RecommendedModels | Where-Object { $RamGiB -ge $_.Ram -and $VramGiB -ge $_.Vram } | Select-Object -First 1
}

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
. (Join-Path $PSScriptRoot 'install_common.ps1')

function Get-CompatiblePython {
    foreach ($command in @('py', 'python')) {
        if (!(Get-Command $command -CommandType Application -ErrorAction SilentlyContinue)) { continue }
        # @(...) keeps an array: a bare '-3' string would splat as '-','3' and make Python read code from stdin.
        $argsForPython = @(if ($command -eq 'py') { '-3' })
        $path = & $command @argsForPython -c 'import sys; sys.exit(1) if sys.version_info < (3, 12) else print(sys.executable)'
        if ($LASTEXITCODE -eq 0 -and $path) { return $path.Trim() }
    }
    throw 'Python 3.12 이상이 필요합니다. PowerShell에서 winget install Python.Python.3.12 실행 후 설치 프로그램을 다시 여세요.'
}

function Receive-File([string]$url, [string]$path, [long]$size) {
    if ($size -le 0) { throw '공식 다운로드의 크기를 확인할 수 없습니다. 잠시 후 다시 실행하세요.' }
    $partial = "$path.$([guid]::NewGuid().ToString('N')).download"
    try {
        Invoke-WebRequest -UseBasicParsing -Uri $url -OutFile $partial
        if ((Get-Item -LiteralPath $partial).Length -ne $size) {
            throw '다운로드가 끝나지 않았습니다. 연결을 확인하고 설치를 다시 실행하세요.'
        }
        & $python -c 'import os,sys; os.replace(*sys.argv[1:])' $partial $path
        Check-Native '받은 파일을 저장하지 못했습니다. AILY를 닫고 폴더 권한과 빈 공간을 확인하세요.'
    } finally {
        if (Test-Path -LiteralPath $partial) { Remove-Item -LiteralPath $partial -Force }
    }
}

function Install-Llama([bool]$cuda) {
    # "latest" is a source-only version tag (e.g. v1.1.1); Windows builds ship in the bNNNN releases marked prerelease.
    $api = 'https://api.github.com/repos/ggml-org/llama.cpp/releases?per_page=20'
    $pattern = if ($cuda) { '-bin-win-cuda-[0-9.]+-x64\.zip$' } else { '-bin-win-cpu-x64\.zip$' }
    $release = $null; $asset = $null
    foreach ($candidate in (Invoke-RestMethod -Uri $api)) {
        if ($candidate.tag_name -notmatch '^b[0-9]+$') { continue }
        $asset = $candidate.assets | Where-Object { $_.name -match "^llama-$($candidate.tag_name)$pattern" } | Sort-Object name | Select-Object -First 1
        if ($asset) { $release = $candidate; break }
    }
    if (!$asset) { throw '최근 릴리스에서 Windows용 llama.cpp를 찾지 못했습니다. 잠시 후 다시 실행하세요.' }
    $runtime = [IO.Path]::GetFileNameWithoutExtension($asset.name)
    $destination = Join-Path $base $runtime
    if (!(Test-Path -LiteralPath (Join-Path $destination 'llama-server.exe') -PathType Leaf)) {
        $assets = @($asset)
        if ($cuda) {
            $suffix = $asset.name -replace '^llama-b[0-9]+-bin-', ''
            $cudaRuntime = $release.assets | Where-Object { $_.name -eq "cudart-llama-bin-$suffix" } | Select-Object -First 1
            if ($cudaRuntime) { $assets += $cudaRuntime }
        }
        $stage = Join-Path $base ("llama-stage-" + [guid]::NewGuid().ToString('N'))
        New-Item -ItemType Directory -Path $stage | Out-Null
        try {
            $extracted = @()
            foreach ($item in $assets) {
                if ($item.name -notmatch '^[A-Za-z0-9_.-]+\.zip$') { throw 'llama.cpp 압축 파일 이름을 확인할 수 없습니다.' }
                $zip = Join-Path $stage $item.name
                $folder = Join-Path $stage ([IO.Path]::GetFileNameWithoutExtension($item.name))
                New-Item -ItemType Directory -Path $folder | Out-Null
                $url = "https://github.com/ggml-org/llama.cpp/releases/download/$($release.tag_name)/$($item.name)"
                Receive-File $url $zip $item.size
                Expand-Archive -LiteralPath $zip -DestinationPath $folder
                $extracted += $folder
            }
            $server = Get-ChildItem -LiteralPath $extracted[0] -Filter 'llama-server.exe' -File -Recurse | Select-Object -First 1
            if (!$server) { throw '압축에서 llama-server.exe를 찾지 못했습니다. 잠시 후 다시 실행하세요.' }
            if ($extracted.Count -gt 1) {
                Get-ChildItem -LiteralPath $extracted[1] -Filter '*.dll' -File -Recurse |
                    Copy-Item -Destination $server.DirectoryName -Force
            }
            [IO.Directory]::Move($server.DirectoryName, $destination)
        } finally {
            $stagePath = [IO.Path]::GetFullPath($stage)
            if ((Split-Path -Parent $stagePath) -eq $base -and (Split-Path -Leaf $stagePath) -match '^llama-stage-[a-f0-9]{32}$') {
                Remove-Item -LiteralPath $stagePath -Recurse -Force
            }
        }
    }
    $pointer = Join-Path $base 'llama-runtime.txt'
    $draft = "$pointer.$([guid]::NewGuid().ToString('N')).tmp"
    try {
        [IO.File]::WriteAllText($draft, $runtime)
        & $python -c 'import os,sys; os.replace(*sys.argv[1:])' $draft $pointer
        Check-Native '모델 서버 경로를 저장하지 못했습니다. AILY를 닫고 다시 실행하세요.'
    } finally {
        if (Test-Path -LiteralPath $draft) { Remove-Item -LiteralPath $draft -Force }
    }
}

function Get-ModelDownload($model) {
    $metadata = Invoke-RestMethod -Uri "https://huggingface.co/api/models/$($model.Repo)/revision/main?blobs=true"
    if ($metadata.sha -notmatch '^[a-f0-9]{40}$') { throw '모델 버전을 확인할 수 없습니다. 잠시 후 다시 실행하세요.' }
    $stem = [regex]::Escape($model.Stem)
    $files = @($metadata.siblings | Where-Object { $_.rfilename -match "^(?:[A-Za-z0-9_-]+/)?$stem\.gguf$" })
    if (!$files.Count) {
        $files = @($metadata.siblings | Where-Object {
            $_.rfilename -match "^(?:[A-Za-z0-9_-]+/)?$stem-[0-9]{5}-of-[0-9]{5}\.gguf$"
        } | Sort-Object rfilename)
        for ($i = 0; $i -lt $files.Count; $i++) {
            $suffix = '-{0:00000}-of-{1:00000}.gguf' -f ($i + 1), $files.Count
            if (!$files[$i].rfilename.EndsWith($suffix, [StringComparison]::OrdinalIgnoreCase)) {
                throw '모델 분할 파일이 모두 확인되지 않았습니다. 잠시 후 다시 실행하세요.'
            }
        }
    }
    if (!$files.Count) { throw '추천 모델 파일을 찾지 못했습니다. 잠시 후 다시 실행하세요.' }
    foreach ($file in $files) {
        $size = if ($file.size) { [long]$file.size } else { [long]$file.lfs.size }
        if ($size -le 0) { throw '추천 모델 파일 크기를 찾지 못했습니다. 잠시 후 다시 실행하세요.' }
        [pscustomobject]@{
            Name = [IO.Path]::GetFileName($file.rfilename)
            Size = $size
            Url = "https://huggingface.co/$($model.Repo)/resolve/$($metadata.sha)/$($file.rfilename)"
        }
    }
}

try {
    $base = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($InstallDir)
    if ($base.Length -gt [IO.Path]::GetPathRoot($base).Length) { $base = $base.TrimEnd('\', '/') }
    $shortcutFolders = @([Environment]::GetFolderPath('DesktopDirectory'), [Environment]::GetFolderPath('Programs'))
    $links = [ordered]@{'AILY' = ''; 'AILY 톡방' = ' --chat'}
    $launcherArgs = '"' + (Join-Path $base 'aily_launcher.pyw') + '"'
    $shell = New-Object -ComObject WScript.Shell
    if ($Uninstall) {
        foreach ($folder in $shortcutFolders) {
            foreach ($name in $links.Keys) {
                $link = Join-Path $folder "$name.lnk"
                if (Test-Path -LiteralPath $link) {
                    $existing = $shell.CreateShortcut($link)
                    if ($existing.WorkingDirectory -eq $base -and $existing.Arguments -eq ($launcherArgs + $links[$name])) {
                        Remove-Item -LiteralPath $link
                    }
                }
            }
        }
        foreach ($task in @(Get-ScheduledTask -TaskName 'AILY PC Model' -ErrorAction SilentlyContinue)) {
            foreach ($action in $task.Actions) {
                $exe = [Environment]::ExpandEnvironmentVariables(([string]$action.Execute).Trim('"'))
                if ($exe -and [IO.Path]::GetFileName($exe) -eq 'llama-server.exe') {
                    if (![IO.Path]::IsPathRooted($exe) -and $action.WorkingDirectory -eq $base) { $exe = Join-Path $base $exe }
                    if ([IO.Path]::IsPathRooted($exe) -and [IO.Path]::GetFullPath($exe).StartsWith(($base.TrimEnd('\') + '\'), [StringComparison]::OrdinalIgnoreCase)) {
                        $task | Unregister-ScheduledTask -Confirm:$false
                        break
                    }
                }
            }
        }
        Write-Host "이 설치의 바로가기와 연결된 모델 예약 작업만 정리했습니다. 설정, 대화, 모델은 $base 에 남아 있습니다."
        exit 0
    }

    Write-Host '[1/5] Python과 PC 사양을 확인합니다.'
    $python = Get-CompatiblePython
    $pythonw = Join-Path (Split-Path -Parent $python) 'pythonw.exe'
    if (!(Test-Path -LiteralPath $pythonw -PathType Leaf)) { throw 'pythonw.exe가 없습니다. Python 3.12 이상을 다시 설치하세요.' }
    $arch = if ($env:PROCESSOR_ARCHITEW6432) { $env:PROCESSOR_ARCHITEW6432 } else { $env:PROCESSOR_ARCHITECTURE }
    if ($arch -ne 'AMD64') { throw '이 설치는 Windows x64 PC에서 사용할 수 있습니다.' }
    $memory = (Get-CimInstance Win32_ComputerSystem).TotalPhysicalMemory
    # 예약된 하드웨어 메모리 때문에 16GB/24GB 장치가 기준보다 조금 낮게 보고될 수 있습니다.
    $ram = [math]::Round($memory / 1GB)
    $nvidia = Get-Command nvidia-smi -CommandType Application -ErrorAction SilentlyContinue
    $vram = 0
    if ($nvidia) {
        $memoryMiB = & $nvidia.Source '--query-gpu=memory.total' '--format=csv,noheader,nounits'
        if ($LASTEXITCODE -eq 0) {
            $largest = $memoryMiB | Where-Object { $_ -match '^\s*[0-9]+\s*$' } | ForEach-Object { [int]$_ } | Measure-Object -Maximum
            $vram = [math]::Round($largest.Maximum / 1024)
        }
    }
    $model = Select-RecommendedModel $ram $vram
    Write-Host "메모리 $ram GiB, NVIDIA 그래픽 메모리 $vram GiB · 추천 모델 $($model.Label)"

    Write-Host '[2/5] 톡방에 필요한 PySide6를 설치합니다.'
    & $python -m pip install --user PySide6
    Check-Native 'PySide6 설치에 실패했습니다. 인터넷 연결을 확인하고 설치 프로그램을 다시 여세요.'
    & $python -m pip install --user 'qrcode[pil]'
    if ($LASTEXITCODE -ne 0) { Write-Warning 'Optional QR package unavailable; OTP manual key remains supported.' }
    New-Item -ItemType Directory -Force -Path $base | Out-Null
    Write-Host '[3/5] 공식 llama.cpp 모델 서버를 준비합니다.'
    $hint = '인터넷 연결과 디스크 공간을 확인하고 설치를 다시 실행하세요. NVIDIA PC에서는 그래픽 드라이버도 확인하세요.'
    [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
    Install-Llama ([bool]$nvidia)

    Write-Host '[4/5] 대화에 사용할 모델을 확인합니다.'
    $configPath = Join-Path $base 'aily_config.json'
    $isNew = !(Test-Path -LiteralPath $configPath)
    $config = if ($isNew) {
        Get-Content -LiteralPath (Join-Path $PSScriptRoot 'aily_config.example.json') -Raw -Encoding UTF8 | ConvertFrom-Json
    } else {
        Write-Host '기존 설정과 대화를 보존합니다.'
        Get-Content -LiteralPath $configPath -Raw -Encoding UTF8 | ConvertFrom-Json
    }
    $modelDir = if ($config.pc_model_dir) { $config.pc_model_dir } else { 'models' }
    if (![IO.Path]::IsPathRooted($modelDir)) { $modelDir = Join-Path $base $modelDir }
    if (!$isNew) {
        $configured = @($config.pc_models.PSObject.Properties.Name)
        if (!$configured.Count) { $configured = @('Qwen3-4B-Instruct-2507-Q4_K_M.gguf') }
        $existingFile = $configured | Where-Object { Test-Path -LiteralPath (Join-Path $modelDir $_) -PathType Leaf } | Select-Object -First 1
        $model = $null
        if (!$existingFile) {
            $model = $RecommendedModels | Where-Object {
                $stem = [regex]::Escape($_.Stem)
                $configured -match "^$stem(?:-00001-of-[0-9]{5})?\.gguf$"
            } | Select-Object -First 1
            if (!$model) { Write-Host '설정에 지정된 모델 파일을 기존 모델 폴더에 넣어 주세요.' }
        }
    }
    if ($model) {
        $downloads = @(Get-ModelDownload $model)
        $first = $downloads[0].Name
        $pending = @($downloads | Where-Object {
            $file = Get-Item -LiteralPath (Join-Path $modelDir $_.Name) -ErrorAction SilentlyContinue
            !$file -or $file.PSIsContainer -or $file.Length -ne $_.Size
        })
        if ($pending.Count) {
            Write-Host "$($model.Label) · 전체 $([math]::Round(($downloads | Measure-Object Size -Sum).Sum / 1GB, 2)) GiB"
            foreach ($file in $pending) { Write-Host "$($file.Url) · $($file.Size) 바이트" }
            if ((Read-Host '지금 모델을 받을까요? [y/N]').Trim() -ieq 'y') {
                New-Item -ItemType Directory -Force -Path $modelDir | Out-Null
                # 첫 파일이 보일 때 나머지 분할 파일은 이미 준비되어 있게 합니다.
                for ($i = $pending.Count - 1; $i -ge 0; $i--) {
                    $file = $pending[$i]
                    Write-Host "모델 파일을 받고 있습니다. $($file.Name)"
                    Receive-File $file.Url (Join-Path $modelDir $file.Name) $file.Size
                }
            } else {
                Write-Host '모델 다운로드를 건너뛰었습니다. 필요할 때 설치 프로그램을 다시 여세요.'
            }
        }
        if ($isNew) {
            $config.pc_models = @{$first = $model.Label}
            $config.pc_task_name = ''
        }
    }

    Write-Host '[5/5] AILY, 인증 키, 바로가기를 준비합니다.'
    $hint = '실행 중인 AILY를 닫고 설치 폴더와 바탕화면의 쓰기 권한을 확인한 뒤 다시 실행하세요.'
    Copy-AilyRuntime $PSScriptRoot $base @('install.ps1','install.cmd','install_common.ps1','setup_helper.py')
    $null = Initialize-AilyKey $python $PSScriptRoot
    if ($isNew) {
        $draft = Join-Path $base ("config-" + [guid]::NewGuid().ToString('N') + '.tmp')
        try {
            [IO.File]::WriteAllText($draft, ($config | ConvertTo-Json -Depth 10))
            if (!(Test-Path -LiteralPath $configPath)) { [IO.File]::Move($draft, $configPath) }
        } finally {
            if (Test-Path -LiteralPath $draft) { Remove-Item -LiteralPath $draft -Force }
        }
    }
    foreach ($folder in $shortcutFolders) {
        foreach ($name in $links.Keys) {
            $link = Join-Path $folder "$name.lnk"
            $arguments = $launcherArgs + $links[$name]
            $shortcut = $shell.CreateShortcut($link)
            if ((Test-Path -LiteralPath $link) -and ($shortcut.WorkingDirectory -ne $base -or $shortcut.Arguments -ne $arguments)) {
                Write-Host "같은 이름의 다른 바로가기 $name 을 보존했습니다. 기존 바로가기 이름을 바꾼 뒤 다시 설치하면 이 설치의 바로가기를 만들 수 있습니다."
                continue
            }
            $shortcut.TargetPath = $pythonw
            $shortcut.Arguments = $arguments
            $shortcut.WorkingDirectory = $base
            $shortcut.Description = $name
            $shortcut.Save()
        }
    }
    Write-Host '설치를 완료했습니다. 브라우저에서 AILY를 엽니다.'
    if (!$isNew) { Write-Host '업데이트 전에 켜져 있던 AILY에는 PC를 다시 시작한 뒤 새 버전이 적용됩니다.' }
    Start-Process -FilePath $pythonw -ArgumentList $launcherArgs -WorkingDirectory $base -WindowStyle Hidden
} catch {
    if ($hint) { Write-Host "설치가 중단됐습니다. $hint" -ForegroundColor Red }
    Write-Host "원인: $($_.Exception.Message)" -ForegroundColor Red
    exit 1
}
