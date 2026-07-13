[CmdletBinding()]
param(
    [ValidateSet('Runtime', 'Full')]
    [string]$Edition = 'Runtime',
    [string]$Version = '',
    [switch]$SkipArchive,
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

function Get-DefaultVersion {
    if (Test-Path -LiteralPath $StatePath) {
        $state = Get-Content -LiteralPath $StatePath -Raw -Encoding UTF8 | ConvertFrom-Json
        if ($state.stable_tag) { return ([string]$state.stable_tag).TrimStart('v') + '-custom.1' }
    }
    return 'custom'
}

function Assert-ReleaseLayout {
    param([Parameter(Mandatory)][string]$Stage, [Parameter(Mandatory)][string]$SelectedEdition)
    $required = @(
        'CapsWriter.exe', 'CapsWriter.ahk', 'start_server.exe', 'start_client.exe',
        'internal', 'core', 'config_server.py', 'config_client.py',
        'tools\Update-CapsWriter.ps1', 'tools\Repair-CapsWriterFirewall.ps1',
        'ffmpeg.exe', 'ffprobe.exe',
        'core\server\engines\llama\bin\llama.dll'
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

function Write-ReleaseManifest {
    param([Parameter(Mandatory)][string]$Stage, [Parameter(Mandatory)][string]$SelectedEdition, [Parameter(Mandatory)][string]$ReleaseVersion)
    $critical = @(
        'CapsWriter.exe', 'start_server.exe', 'start_client.exe',
        'ffmpeg.exe', 'ffprobe.exe', 'tools\Update-CapsWriter.ps1',
        'tools\merge_capswriter_config.py', 'config_server.py', 'config_client.py'
    )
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
    if (-not $Version) { $Version = Get-DefaultVersion }
    $safeVersion = $Version -replace '[^0-9A-Za-z._-]', '-'
    $folderName = "CapsWriter-Offline-$safeVersion-$($Edition.ToLowerInvariant())"
    $stage = Assert-UnderProject (Join-Path $StageParent $folderName)
    $archive = Assert-UnderProject (Join-Path $ReleaseRoot "$folderName.zip")

    New-Item -ItemType Directory -Path $StageParent, $ReleaseRoot -Force | Out-Null
    if (Test-Path -LiteralPath $stage) {
        Remove-Item -LiteralPath $stage -Recurse -Force
    }

    $excludedDirs = @(
        '.git', '.upgrade', 'logs', 'audio', '日记',
        'build', 'dist', 'release', '__pycache__'
    )
    # 年份目录是识别日记输出；封版时一律排除，防止误带个人内容。
    $excludedDirs += @(Get-ChildItem -LiteralPath $Root -Directory | Where-Object Name -Match '^\d{4}$' | ForEach-Object Name)
    if ($Edition -eq 'Runtime') { $excludedDirs += 'models' }

    Write-Host "正在创建独立发行目录：$folderName"
    $args = @($Root, $stage, '/MIR', '/XJ', '/R:2', '/W:1', '/NFL', '/NDL', '/NP', '/XD') + $excludedDirs
    Invoke-RobocopyChecked $args

    Assert-ReleaseLayout $stage $Edition
    Write-ReleaseManifest $stage $Edition $Version

    if (-not $SkipArchive) {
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
