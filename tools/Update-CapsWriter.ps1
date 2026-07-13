[CmdletBinding()]
param(
    [switch]$CheckOnly,
    [switch]$Force,
    [switch]$UpdateModels,
    [switch]$SelfTest,
    [switch]$NoPause
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'

$Root = [IO.Path]::GetFullPath((Split-Path -Parent $PSScriptRoot))
$UpgradeRoot = Join-Path $Root '.upgrade'
$Downloads = Join-Path $UpgradeRoot 'downloads'
$WorkRoot = Join-Path $UpgradeRoot 'updater'
$BackupsRoot = Join-Path $UpgradeRoot 'backups'
$StatePath = Join-Path $PSScriptRoot 'update-state.json'
$RepoApi = 'https://api.github.com/repos/HaujetZhao/CapsWriter-Offline'
$Headers = @{ 'User-Agent' = 'CapsWriter-Local-Updater/1.0'; Accept = 'application/vnd.github+json' }
# 只有经过本地启动器、配置迁移、模型和回滚验证的稳定版才允许自动安装。
# 发现不在列表中的新版本时，CheckOnly 仍会报告，但实际更新会失败关闭。
$ValidatedRuntimeTags = @('v2.6')

function Test-RuntimeTagValidated {
    param([Parameter(Mandatory)][string]$Tag)
    return $ValidatedRuntimeTags -contains $Tag
}

$OverlayDirs = @('.git', '.upgrade', 'models', 'logs', 'audio', '日记', 'LLM', 'tools')
$OverlayFiles = @(
    'CapsWriter.ahk', 'CapsWriter.exe', 'CapsWriter.ico', 'CapsWriter (inverse).ico',
    'ffmpeg.exe', 'ffprobe.exe', 'FFmpeg-LICENSE.txt', 'FFmpeg-README.md',
    'config_client.py', 'config_server.py', 'hot.txt', 'hot-rule.txt', 'hot-server.txt',
    'hot-rectify.txt', 'mode.ini', '改动说明.md', '.gitignore'
)
$BackupExcludedDirs = @('.git', '.upgrade', 'models', 'logs', 'audio', '日记', '__pycache__')
$ModelAssets = @(
    'Qwen3-ASR-1.7B-q4_k.zip',
    'Qwen3-ForcedAligner-0.6B.zip',
    'Fun-ASR-Nano-GGUF.zip',
    'Sensevoice-Small-ONNX.zip'
)
$ModelMarkers = @{
    'Qwen3-ASR-1.7B-q4_k.zip' = 'Qwen3-ASR\Qwen3-ASR-1.7B\qwen3_asr_llm.gguf'
    'Qwen3-ForcedAligner-0.6B.zip' = 'Qwen3-ForcedAligner\Qwen3-ForcedAligner-0.6B\qwen3_aligner_llm.q5_k.gguf'
    'Fun-ASR-Nano-GGUF.zip' = 'Fun-ASR-Nano\Fun-ASR-Nano-GGUF\Fun-ASR-Nano-Decoder.q5_k.gguf'
    'Sensevoice-Small-ONNX.zip' = 'SenseVoice-Small\Sensevoice-Small-ONNX\SenseVoice-Encoder.fp16.onnx'
}

function Assert-UnderRoot {
    param([Parameter(Mandatory)][string]$Path, [switch]$AllowRoot)
    $full = [IO.Path]::GetFullPath($Path)
    $prefix = $Root.TrimEnd('\') + '\'
    if ($AllowRoot -and $full.TrimEnd('\') -eq $Root.TrimEnd('\')) { return $full }
    if (-not $full.StartsWith($prefix, [StringComparison]::OrdinalIgnoreCase)) {
        throw "路径越出 CapsWriter 工作区：$full"
    }
    return $full
}

function Invoke-RobocopyChecked {
    param([Parameter(Mandatory)][string[]]$Arguments)
    # Robocopy 的标准输出不能进入 PowerShell 返回管道，否则调用方接收
    # New-RuntimeBackup 的结果时会得到“日志行 + 备份路径”的数组，导致回滚失效。
    $robocopyOutput = @(& robocopy.exe @Arguments 2>&1)
    $code = $LASTEXITCODE
    if ($code -gt 7) {
        $details = ($robocopyOutput | Select-Object -Last 30) -join [Environment]::NewLine
        throw "Robocopy 失败，退出码：$code`n$details"
    }
    if ($VerbosePreference -ne 'SilentlyContinue') {
        $robocopyOutput | ForEach-Object { Write-Verbose ([string]$_) }
    }
}

function Read-State {
    if (-not (Test-Path -LiteralPath $StatePath)) { return $null }
    return Get-Content -LiteralPath $StatePath -Raw -Encoding UTF8 | ConvertFrom-Json
}

function Write-State {
    param([Parameter(Mandatory)]$State)
    $State | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath $StatePath -Encoding UTF8
}

function Get-StableRelease {
    $releases = Invoke-RestMethod -Uri "$RepoApi/releases?per_page=30" -Headers $Headers
    $release = @($releases) |
        Where-Object { -not $_.draft -and -not $_.prerelease -and $_.tag_name -match '^v\d+(\.\d+)+$' } |
        Sort-Object { [datetime]$_.published_at } -Descending |
        Select-Object -First 1
    if (-not $release) { throw 'GitHub 上没有找到稳定版本。' }
    return $release
}

function Get-RuntimeAsset {
    param([Parameter(Mandatory)]$Release)
    $asset = @($Release.assets) |
        Where-Object { $_.name -match '^CapsWriter-Offline-\d+\.zip$' } |
        Sort-Object size -Descending |
        Select-Object -First 1
    if (-not $asset) { throw "版本 $($Release.tag_name) 没有找到 Windows 发行包。" }
    return $asset
}

function Download-Asset {
    param([Parameter(Mandatory)]$Asset, [Parameter(Mandatory)][string]$Destination)
    $Destination = Assert-UnderRoot $Destination
    if ((Test-Path -LiteralPath $Destination) -and (Get-Item -LiteralPath $Destination).Length -eq [int64]$Asset.size) {
        Write-Host "复用已下载文件：$($Asset.name)"
    } else {
        Write-Host "下载：$($Asset.name)（$([math]::Round($Asset.size / 1MB, 1)) MB）"
        Invoke-WebRequest -Uri $Asset.browser_download_url -Headers $Headers -OutFile $Destination
    }
    $item = Get-Item -LiteralPath $Destination
    if ($item.Length -ne [int64]$Asset.size) { throw "下载大小校验失败：$($Asset.name)" }
    $sha256 = (Get-FileHash -LiteralPath $Destination -Algorithm SHA256).Hash
    if ($Asset.PSObject.Properties.Name -contains 'digest' -and $Asset.digest) {
        $expected = ([string]$Asset.digest -replace '^sha256:', '').ToUpperInvariant()
        if ($expected -and $sha256 -ne $expected) { throw "SHA256 校验失败：$($Asset.name)" }
    }
    return $sha256
}

function Expand-ZipWithTar {
    param([Parameter(Mandatory)][string]$Archive, [Parameter(Mandatory)][string]$Destination)
    $Destination = Assert-UnderRoot $Destination
    New-Item -ItemType Directory -Path $Destination -Force | Out-Null
    & tar.exe -xf $Archive -C $Destination
    if ($LASTEXITCODE -ne 0) { throw "解压失败：$Archive" }
}

function Get-PackageRoot {
    param([Parameter(Mandatory)][string]$ExtractRoot)
    $server = Get-ChildItem -LiteralPath $ExtractRoot -Recurse -File -Filter 'start_server.exe' |
        Select-Object -First 1
    if (-not $server) { throw '发行包中缺少 start_server.exe。' }
    $package = $server.Directory.FullName
    foreach ($required in @('start_client.exe', 'internal', 'core', 'config_client.py', 'config_server.py')) {
        if (-not (Test-Path -LiteralPath (Join-Path $package $required))) {
            throw "发行包结构不完整，缺少：$required"
        }
    }
    return $package
}

function Merge-Configs {
    param([Parameter(Mandatory)][string]$PackageRoot, [Parameter(Mandatory)][string]$OutputRoot)
    $python = Get-Command py -ErrorAction SilentlyContinue
    if (-not $python) { $python = Get-Command python -ErrorAction SilentlyContinue }
    if (-not $python) { throw '未找到 Python，无法安全迁移配置。请先安装 Python 3，或手工更新。' }
    New-Item -ItemType Directory -Path $OutputRoot -Force | Out-Null
    foreach ($name in @('config_server.py', 'config_client.py')) {
        $old = Join-Path $Root $name
        $new = Join-Path $PackageRoot $name
        $output = Join-Path $OutputRoot $name
        $arguments = @()
        if ($python.Name -eq 'py.exe') { $arguments += '-3' }
        $arguments += @((Join-Path $PSScriptRoot 'merge_capswriter_config.py'), $old, $new, $output)
        & $python.Source @arguments
        if ($LASTEXITCODE -ne 0) { throw "配置迁移失败：$name" }
    }
}

function Stop-CapsWriterServices {
    $items = @(Get-CimInstance Win32_Process | Where-Object {
        $_.Name -in @('start_server.exe', 'start_client.exe') -and
        $_.ExecutablePath -and
        ([IO.Path]::GetFullPath($_.ExecutablePath)).StartsWith($Root.TrimEnd('\') + '\', [StringComparison]::OrdinalIgnoreCase)
    })
    if (-not $items) { return }
    $ids = @{}; foreach ($item in $items) { $ids[[int]$item.ProcessId] = $true }
    $roots = @($items | Where-Object { -not $ids.ContainsKey([int]$_.ParentProcessId) })
    foreach ($item in $roots) {
        Write-Host "停止 $($item.Name)，PID $($item.ProcessId)"
        & taskkill.exe /PID $item.ProcessId /T /F | Out-Null
    }
}

function Remove-GgufRuntimeBins {
    $paths = @(
        'core\server\engines\qwen_asr_gguf\inference\bin',
        'core\server\engines\fun_asr_gguf\inference\bin',
        'core\server\engines\force_aligner_gguf\inference\bin'
    )
    foreach ($relative in $paths) {
        $path = Assert-UnderRoot (Join-Path $Root $relative)
        $item = Get-Item -LiteralPath $path -Force -ErrorAction SilentlyContinue
        if (-not $item) { continue }
        if (($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) {
            [IO.Directory]::Delete($path)
        } else {
            Remove-Item -LiteralPath $path -Recurse -Force
        }
    }
}

function Ensure-GgufRuntimeBins {
    $central = Assert-UnderRoot (Join-Path $Root 'core\server\engines\llama\bin')
    if (-not (Test-Path -LiteralPath (Join-Path $central 'llama.dll'))) {
        throw "发行包缺少 llama.cpp DLL：$central"
    }
    $paths = @(
        'core\server\engines\qwen_asr_gguf\inference\bin',
        'core\server\engines\fun_asr_gguf\inference\bin',
        'core\server\engines\force_aligner_gguf\inference\bin'
    )
    foreach ($relative in $paths) {
        $path = Assert-UnderRoot (Join-Path $Root $relative)
        $item = Get-Item -LiteralPath $path -Force -ErrorAction SilentlyContinue
        if ($item) {
            if (($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) {
                [IO.Directory]::Delete($path)
            } else {
                Remove-Item -LiteralPath $path -Recurse -Force
            }
        }
        New-Item -ItemType Directory -Path $path -Force | Out-Null
        Invoke-RobocopyChecked @($central, $path, '/MIR', '/XJ', '/R:2', '/W:1', '/NFL', '/NDL', '/NP')
        if (-not (Test-Path -LiteralPath (Join-Path $path 'llama.dll'))) {
            throw "GGUF 本地运行库复制失败：$path"
        }
    }
}

function New-RuntimeBackup {
    $stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
    $backup = Assert-UnderRoot (Join-Path $BackupsRoot $stamp)
    New-Item -ItemType Directory -Path $backup -Force | Out-Null
    $args = @($Root, $backup, '/MIR', '/XJ', '/R:2', '/W:1', '/NFL', '/NDL', '/NP', '/XD') + $BackupExcludedDirs
    Invoke-RobocopyChecked $args
    return $backup
}

function Restore-RuntimeBackup {
    param([Parameter(Mandatory)][string]$Backup)
    $Backup = Assert-UnderRoot $Backup
    Write-Host '更新失败，正在恢复更新前备份……' -ForegroundColor Yellow
    $args = @($Backup, $Root, '/MIR', '/XJ', '/R:2', '/W:1', '/NFL', '/NDL', '/NP', '/XD') + @('.git', '.upgrade', 'models', 'logs', 'audio', '日记')
    $restoreError = $null
    try {
        Invoke-RobocopyChecked $args
    } catch {
        $restoreError = $_
    } finally {
        # 即使某个被外部程序锁定的普通文件暂时无法恢复，也必须修复启动所需的
        # 重建 GGUF 引擎的本地 DLL 副本，避免一次失败更新让三个识别引擎同时不可用。
        Ensure-GgufRuntimeBins
    }
    if ($restoreError) { throw $restoreError }
}

function Sync-Runtime {
    param([Parameter(Mandatory)][string]$PackageRoot, [Parameter(Mandatory)][string]$MergedConfigRoot)
    Assert-UnderRoot $Root -AllowRoot | Out-Null
    $args = @($PackageRoot, $Root, '/MIR', '/XJ', '/R:2', '/W:1', '/NFL', '/NDL', '/NP', '/XD') + $OverlayDirs + @('/XF') + $OverlayFiles
    Invoke-RobocopyChecked $args
    Copy-Item -LiteralPath (Join-Path $MergedConfigRoot 'config_server.py') -Destination (Join-Path $Root 'config_server.py') -Force
    Copy-Item -LiteralPath (Join-Path $MergedConfigRoot 'config_client.py') -Destination (Join-Path $Root 'config_client.py') -Force
}

function Update-OfficialModels {
    param([Parameter(Mandatory)]$State)
    $release = Invoke-RestMethod -Uri "$RepoApi/releases/tags/models" -Headers $Headers
    $stage = Assert-UnderRoot (Join-Path $WorkRoot 'models')
    New-Item -ItemType Directory -Path $stage -Force | Out-Null
    $records = [ordered]@{}
    foreach ($name in $ModelAssets) {
        $asset = @($release.assets) | Where-Object name -eq $name | Select-Object -First 1
        if (-not $asset) { throw "模型发布页缺少：$name" }
        $known = $null
        if ($State -and $State.PSObject.Properties.Name -contains 'models' -and $State.models) {
            $known = $State.models.PSObject.Properties[$name]
        }
        $marker = Join-Path (Join-Path $Root 'models') $ModelMarkers[$name]
        if (-not $Force -and $known -and $known.Value.updated_at -eq $asset.updated_at -and (Test-Path -LiteralPath $marker)) {
            Write-Host "模型未更新：$name"
            $records[$name] = $known.Value
            continue
        }
        $zip = Join-Path $Downloads $name
        $sha = Download-Asset $asset $zip
        $assetStage = Join-Path $stage ([IO.Path]::GetFileNameWithoutExtension($name))
        if (Test-Path -LiteralPath $assetStage) {
            Assert-UnderRoot $assetStage | Out-Null
            Remove-Item -LiteralPath $assetStage -Recurse -Force
        }
        Expand-ZipWithTar $zip $assetStage
        Invoke-RobocopyChecked @($assetStage, (Join-Path $Root 'models'), '/E', '/R:2', '/W:1', '/NFL', '/NDL', '/NP')
        $records[$name] = [ordered]@{ updated_at = $asset.updated_at; size = $asset.size; sha256 = $sha }
    }
    return [pscustomobject]$records
}

function Remove-OldBackups {
    if (-not (Test-Path -LiteralPath $BackupsRoot)) { return }
    $old = @(Get-ChildItem -LiteralPath $BackupsRoot -Directory | Sort-Object Name -Descending | Select-Object -Skip 2)
    foreach ($item in $old) {
        $path = Assert-UnderRoot $item.FullName
        Remove-Item -LiteralPath $path -Recurse -Force
    }
}

if ($SelfTest) {
    if (-not (Test-RuntimeTagValidated 'v2.6')) { throw '更新器自检失败：已验证版本未被放行。' }
    if (Test-RuntimeTagValidated 'v999.0-unverified') { throw '更新器自检失败：未知版本未被拒绝。' }
    Write-Host '更新器自检通过：已验证版本放行，未知版本失败关闭。' -ForegroundColor Green
    return
}

New-Item -ItemType Directory -Path $Downloads, $WorkRoot, $BackupsRoot -Force | Out-Null
$lockPath = Join-Path $UpgradeRoot 'update.lock'
$lock = $null
$backup = $null
$updated = $false

try {
    $lock = [IO.File]::Open($lockPath, 'OpenOrCreate', 'ReadWrite', 'None')
    $state = Read-State
    $release = Get-StableRelease
    $asset = Get-RuntimeAsset $release
    $currentTag = if ($state -and $state.PSObject.Properties.Name -contains 'stable_tag') { $state.stable_tag } else { '未知' }
    Write-Host "当前稳定基线：$currentTag"
    Write-Host "GitHub 最新稳定版：$($release.tag_name)"

    $releaseValidated = Test-RuntimeTagValidated $release.tag_name
    if ($CheckOnly) {
        if ($currentTag -eq $release.tag_name) { Write-Host '主程序已是最新稳定版。' -ForegroundColor Green }
        elseif ($releaseValidated) { Write-Host '发现已经过本地适配验证的新版，可执行受控更新。' -ForegroundColor Cyan }
        else { Write-Host "发现新版 $($release.tag_name)，但尚未通过本地适配验证；自动安装已锁定，请先按更新维护手册检查。" -ForegroundColor Yellow }
        return
    }

    $needsRuntime = $Force -or $currentTag -ne $release.tag_name
    if ($needsRuntime -and -not $releaseValidated) {
        throw "拒绝自动安装未经本地适配验证的稳定版：$($release.tag_name)。请先按更新维护手册完成差异审查、冷启动和回滚验证。"
    }

    if (-not $needsRuntime -and -not $UpdateModels) {
        Write-Host '没有需要安装的更新。' -ForegroundColor Green
        return
    }

    if ($needsRuntime) {
        $runtimeZip = Join-Path $Downloads $asset.name
        $runtimeSha = Download-Asset $asset $runtimeZip
        $extract = Assert-UnderRoot (Join-Path $WorkRoot 'runtime')
        if (Test-Path -LiteralPath $extract) { Remove-Item -LiteralPath $extract -Recurse -Force }
        Expand-ZipWithTar $runtimeZip $extract
        $package = Get-PackageRoot $extract
        $merged = Assert-UnderRoot (Join-Path $WorkRoot 'merged-config')
        Merge-Configs $package $merged

        Write-Host '创建更新前运行时备份……'
        $backup = New-RuntimeBackup
        Stop-CapsWriterServices
        Remove-GgufRuntimeBins
        Write-Host '同步上游稳定版，同时保留本地覆盖层……'
        Sync-Runtime $package $merged
        Ensure-GgufRuntimeBins

        $modelsState = if ($state -and $state.PSObject.Properties.Name -contains 'models') { $state.models } else { $null }
        $ffmpegState = if ($state -and $state.PSObject.Properties.Name -contains 'ffmpeg') { $state.ffmpeg } else { $null }
        $state = [pscustomobject][ordered]@{
            stable_tag = $release.tag_name
            runtime_asset = $asset.name
            runtime_sha256 = $runtimeSha
            release_published_at = $release.published_at
            updated_at = (Get-Date).ToString('o')
            models = $modelsState
            ffmpeg = $ffmpegState
        }
        $updated = $true
    }

    if ($UpdateModels) {
        Write-Host '检查官方模型资产……'
        $modelState = Update-OfficialModels $state
        if (-not $state) { $state = [pscustomobject][ordered]@{ stable_tag = $release.tag_name } }
        $state | Add-Member -NotePropertyName models -NotePropertyValue $modelState -Force
        $state | Add-Member -NotePropertyName updated_at -NotePropertyValue (Get-Date).ToString('o') -Force
        $updated = $true
    }

    if ($updated) {
        Write-State $state
        Remove-OldBackups
        Write-Host '更新完成。请从 CapsWriter 托盘重新启动软件。' -ForegroundColor Green
    }
} catch {
    Write-Host $_ -ForegroundColor Red
    if ($backup -and (Test-Path -LiteralPath $backup)) {
        try { Restore-RuntimeBackup $backup } catch { Write-Host "自动恢复也失败：$_" -ForegroundColor Red }
    }
    throw
} finally {
    if ($lock) { $lock.Dispose() }
    if (-not $NoPause) { [void](Read-Host '按 Enter 关闭') }
}
