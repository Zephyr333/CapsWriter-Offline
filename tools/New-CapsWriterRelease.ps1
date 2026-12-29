[CmdletBinding()]
param(
    [ValidateSet('Runtime', 'Full')]
    [string]$Edition = 'Runtime',
    [string]$Version = '',
    [switch]$SkipArchive,
    [switch]$FolderOnly,
    [switch]$NoPause
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'

$Root = [IO.Path]::GetFullPath((Split-Path -Parent $PSScriptRoot))
$UpgradeRoot = Join-Path $Root '.upgrade'
$StageParent = Join-Path $UpgradeRoot 'release-staging'
$ReleaseRoot = Join-Path $Root 'release'
$StatePath = Join-Path $PSScriptRoot 'update-state.json'

function Assert-UnderProject {
    param([Parameter(Mandatory)][string]$Path)
    $full = [IO.Path]::GetFullPath($Path)
    $prefix = $Root.TrimEnd('\') + '\'
    if (-not $full.StartsWith($prefix, [StringComparison]::OrdinalIgnoreCase)) {
        throw "路径越出 CapsWriter 工作区：$full"
    }
    return $full
}

function Invoke-RobocopyChecked {
    param([Parameter(Mandatory)][string[]]$Arguments)
    $output = @(& robocopy.exe @Arguments 2>&1)
    $code = $LASTEXITCODE
    if ($code -gt 7) {
        $details = ($output | Select-Object -Last 30) -join [Environment]::NewLine
        throw "Robocopy 失败，退出码：$code`n$details"
    }
}

function Copy-ReleaseDirectory {
    param(
        [Parameter(Mandatory)][string]$RelativePath,
        [string[]]$ExcludedDirectories = @(),
        [string[]]$ExcludedFiles = @()
    )
    $source = Assert-UnderProject (Join-Path $Root $RelativePath)
    $destination = Assert-UnderProject (Join-Path $stage $RelativePath)
    if (-not (Test-Path -LiteralPath $source -PathType Container)) {
        throw "缺少发行目录：$RelativePath"
    }
    New-Item -ItemType Directory -Path $destination -Force | Out-Null
    $args = @($source, $destination, '/MIR', '/XJ', '/R:2', '/W:1', '/NFL', '/NDL', '/NP')
    if ($ExcludedDirectories) { $args += @('/XD') + $ExcludedDirectories }
    if ($ExcludedFiles) { $args += @('/XF') + $ExcludedFiles }
    Invoke-RobocopyChecked $args
}

function Get-DefaultVersion {
    if (Test-Path -LiteralPath $StatePath) {
        $state = Get-Content -LiteralPath $StatePath -Raw -Encoding UTF8 | ConvertFrom-Json
        if ($state.stable_tag) { return ([string]$state.stable_tag).TrimStart('v') + '-custom.13' }
    }
    return 'custom'
}

function Assert-ReleaseLayout {
    param([Parameter(Mandatory)][string]$Stage, [Parameter(Mandatory)][string]$SelectedEdition)
    $required = @(
        'CapsWriter.exe', 'start_server.exe', 'start_client.exe',
        'internal', 'core', 'config_server.py', 'config_client.py',
        'internal\python313.dll', 'internal\codecs.pyc',
        'internal\encodings\__init__.pyc',
        'tools\Update-CapsWriter.ps1',
        'tools\Install-FFmpeg.ps1', 'tools\merge_capswriter_config.py',
        'ffmpeg.exe', 'ffprobe.exe',
        'core\server\engines\llama\bin\llama.dll',
        'core\server\engines\qwen_asr_gguf\inference\bin\llama.dll',
        'core\server\engines\fun_asr_gguf\inference\bin\llama.dll',
        'core\server\engines\force_aligner_gguf\inference\bin\llama.dll'
    )
    if ($SelectedEdition -eq 'Full') {
        $required += @(
            'models\Qwen3-ASR\Qwen3-ASR-1.7B\qwen3_asr_llm.gguf',
            'models\Qwen3-ForcedAligner\Qwen3-ForcedAligner-0.6B\qwen3_aligner_llm.q5_k.gguf',
            'models\Fun-ASR-Nano\Fun-ASR-Nano-GGUF\Fun-ASR-Nano-Decoder.q5_k.gguf',
            'models\SenseVoice-Small\Sensevoice-Small-ONNX\SenseVoice-Encoder.fp16.onnx'
        )
    }
    $missing = @($required | Where-Object { -not (Test-Path -LiteralPath (Join-Path $Stage $_)) })
    if ($missing) { throw "发行目录结构不完整：`n$($missing -join "`n")" }
}

function Assert-NoDevelopmentPayload {
    param([Parameter(Mandatory)][string]$Stage)
    $stagePrefix = $Stage.TrimEnd('\') + '\'
    $forbidden = '(?i)(^|/)(\.git|\.upgrade|logs?|docs|__pycache__|export)(/|$)|' +
        '(^|/)(CapsWriter\.ahk|start_(server|client)\.py|block_mouse_forward\.py|' +
        'build[^/]*\.spec|requirements[^/]*\.txt|zip_release\.py|CLAUDE\.md|AGENTS\.md)$|' +
        '\.(ipynb|bak)$'
    $leaks = @(
        Get-ChildItem -LiteralPath $Stage -Recurse -Force | Where-Object {
            $relative = $_.FullName.Substring($stagePrefix.Length).Replace('\', '/')
            $relative -match $forbidden
        } | ForEach-Object { $_.FullName.Substring($stagePrefix.Length) }
    )
    $links = @(
        Get-ChildItem -LiteralPath $Stage -Recurse -Force | Where-Object {
            $_.Attributes -band [IO.FileAttributes]::ReparsePoint
        } | ForEach-Object { $_.FullName.Substring($stagePrefix.Length) }
    )
    if ($leaks -or $links) {
        $details = @($leaks + $links | Sort-Object -Unique)
        throw "发行目录包含开发文件或外部链接：`n$($details -join "`n")"
    }
}

function Write-ReleaseManifest {
    param([Parameter(Mandatory)][string]$Stage, [Parameter(Mandatory)][string]$SelectedEdition, [Parameter(Mandatory)][string]$ReleaseVersion)
    $critical = @(
        'CapsWriter.exe', 'start_server.exe', 'start_client.exe',
        'ffmpeg.exe', 'ffprobe.exe', 'tools\Update-CapsWriter.ps1',
        'tools\merge_capswriter_config.py', 'config_server.py', 'config_client.py',
        'core\server\engines\qwen_asr_gguf\inference\bin\llama.dll',
        'core\server\engines\fun_asr_gguf\inference\bin\llama.dll',
        'core\server\engines\force_aligner_gguf\inference\bin\llama.dll'
    )
    if ($SelectedEdition -eq 'Full') {
        $critical += @(
            'models\Qwen3-ASR\Qwen3-ASR-1.7B\qwen3_asr_llm.gguf',
            'models\Qwen3-ForcedAligner\Qwen3-ForcedAligner-0.6B\qwen3_aligner_llm.q5_k.gguf',
            'models\Fun-ASR-Nano\Fun-ASR-Nano-GGUF\Fun-ASR-Nano-Decoder.q5_k.gguf',
            'models\SenseVoice-Small\Sensevoice-Small-ONNX\SenseVoice-Encoder.fp16.onnx'
        )
    }
    $records = foreach ($relative in $critical) {
        $path = Join-Path $Stage $relative
        if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { continue }
        $item = Get-Item -LiteralPath $path
        [ordered]@{
            path = $relative.Replace('\', '/')
            size = $item.Length
            sha256 = (Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash
        }
    }
    $manifest = [ordered]@{
        product = 'CapsWriter Offline Custom'
        version = $ReleaseVersion
        edition = $SelectedEdition
        created_at = (Get-Date).ToString('o')
        upstream = if (Test-Path -LiteralPath $StatePath) { Get-Content -LiteralPath $StatePath -Raw -Encoding UTF8 | ConvertFrom-Json } else { $null }
        critical_files = @($records)
    }
    $manifest | ConvertTo-Json -Depth 10 | Set-Content -LiteralPath (Join-Path $Stage 'RELEASE-MANIFEST.json') -Encoding UTF8
}

try {
    if ($SkipArchive -and $FolderOnly) { throw '-SkipArchive 与 -FolderOnly 不能同时使用。' }
    if (-not $Version) { $Version = Get-DefaultVersion }
    $safeVersion = $Version -replace '[^0-9A-Za-z._-]', '-'
    $folderName = "CapsWriter-Offline-$safeVersion-$($Edition.ToLowerInvariant())"
    $stage = Assert-UnderProject (Join-Path $StageParent $folderName)
    $archive = Assert-UnderProject (Join-Path $ReleaseRoot "$folderName.zip")
    $folderOutput = Assert-UnderProject (Join-Path $ReleaseRoot $folderName)

    New-Item -ItemType Directory -Path $StageParent, $ReleaseRoot -Force | Out-Null
    if (Test-Path -LiteralPath $stage) {
        Remove-Item -LiteralPath $stage -Recurse -Force
    }

    # 发行目录采用白名单，不再镜像整个项目根目录。
    $runtimeFiles = @(
        'CapsWriter.exe', 'CapsWriter.ico', 'CapsWriter (inverse).ico',
        'start_server.exe', 'start_client.exe',
        'config_server.py', 'config_client.py', 'mode.ini',
        'hot.txt', 'hot-rule.txt', 'hot-server.txt',
        'ffmpeg.exe', 'ffprobe.exe', 'FFmpeg-LICENSE.txt', 'FFmpeg-README.md',
        'LICENSE', 'readme.md', 'assets\icon.ico',
        'tools\Update-CapsWriter.ps1', 'tools\merge_capswriter_config.py',
        'tools\Install-FFmpeg.ps1',
        'tools\update-state.json'
    )

    Write-Host "正在创建独立发行目录：$folderName"
    New-Item -ItemType Directory -Path $stage -Force | Out-Null
    foreach ($relative in $runtimeFiles) {
        $source = Assert-UnderProject (Join-Path $Root $relative)
        if (-not (Test-Path -LiteralPath $source -PathType Leaf)) { throw "缺少发行文件：$relative" }
        $destination = Assert-UnderProject (Join-Path $stage $relative)
        New-Item -ItemType Directory -Path (Split-Path -Parent $destination) -Force | Out-Null
        Copy-Item -LiteralPath $source -Destination $destination -Force
    }

    # internal 中的 .pyc 是 PyInstaller 外置的 Python 标准库与依赖，属于必要运行时，
    # 不能按普通缓存排除。
    Copy-ReleaseDirectory 'internal'
    # core 是上游运行时主动从外部导入的模块，不能删除；只排除模型转换、
    # Notebook、备份和缓存等开发内容。
    Copy-ReleaseDirectory 'core' @('__pycache__', 'export') @(
        '*.pyc', '*.ipynb', '*.bak', '*.typed',
        'hotword_standalone.py', 'hotword_generate_nb.py', 'clean_assets.py'
    )
    # LLM/*.py 是用户可编辑的角色配置，运行时会动态扫描，必须保留。
    Copy-ReleaseDirectory 'LLM' @('__pycache__') @('*.pyc')
    if ($Edition -eq 'Full') {
        # Full 版只封装当前维护并通过校验的四套官方模型。models 根目录中的
        # Notebook、演示音频、模型转换脚本和旧引擎资产不属于交付运行时。
        foreach ($modelPath in @(
            'models\Qwen3-ASR\Qwen3-ASR-1.7B',
            'models\Qwen3-ForcedAligner\Qwen3-ForcedAligner-0.6B',
            'models\Fun-ASR-Nano\Fun-ASR-Nano-GGUF',
            'models\SenseVoice-Small\Sensevoice-Small-ONNX'
        )) {
            Copy-ReleaseDirectory $modelPath
        }
    }

    Assert-NoDevelopmentPayload $stage
    Assert-ReleaseLayout $stage $Edition
    Write-ReleaseManifest $stage $Edition $Version

    if ($FolderOnly) {
        if (Test-Path -LiteralPath $folderOutput) {
            Remove-Item -LiteralPath $folderOutput -Recurse -Force
        }
        Move-Item -LiteralPath $stage -Destination $folderOutput
        Assert-NoDevelopmentPayload $folderOutput
        Assert-ReleaseLayout $folderOutput $Edition
        Write-Host "完整发行文件夹已生成：$folderOutput" -ForegroundColor Green
    } elseif (-not $SkipArchive) {
        if (Test-Path -LiteralPath $archive) { Remove-Item -LiteralPath $archive -Force }
        Write-Host "正在生成 ZIP：$archive"
        & tar.exe -a -cf $archive -C $StageParent $folderName
        if ($LASTEXITCODE -ne 0) { throw "ZIP 创建失败，tar 退出码：$LASTEXITCODE" }
        if (-not (Test-Path -LiteralPath $archive) -or (Get-Item -LiteralPath $archive).Length -le 0) {
            throw 'ZIP 创建后为空或不存在。'
        }
        $listing = @(& tar.exe -tf $archive)
        foreach ($requiredEntry in @(
            "$folderName/CapsWriter.exe",
            "$folderName/start_server.exe",
            "$folderName/start_client.exe",
            "$folderName/ffmpeg.exe",
            "$folderName/tools/Update-CapsWriter.ps1",
            "$folderName/RELEASE-MANIFEST.json"
        )) {
            if ($listing -notcontains $requiredEntry) { throw "ZIP 校验失败，缺少：$requiredEntry" }
        }
        Write-Host "封版包已生成：$archive" -ForegroundColor Green
        Write-Host "SHA256：$((Get-FileHash -LiteralPath $archive -Algorithm SHA256).Hash)"
    } else {
        Write-Host "发行目录检查通过：$stage" -ForegroundColor Green
    }
} finally {
    if (-not $NoPause) { [void](Read-Host '按 Enter 关闭') }
}
