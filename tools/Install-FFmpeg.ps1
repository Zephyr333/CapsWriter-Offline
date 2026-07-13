[CmdletBinding()]
param(
    [switch]$Force,
    [switch]$NoPause
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'

$Root = [IO.Path]::GetFullPath((Split-Path -Parent $PSScriptRoot))
$UpgradeRoot = Join-Path $Root '.upgrade'
$Downloads = Join-Path $UpgradeRoot 'downloads'
$ExtractRoot = Join-Path $UpgradeRoot 'ffmpeg-install'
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

function Assert-Hash {
    param([Parameter(Mandatory)][string]$Path, [Parameter(Mandatory)][string]$Expected)
    $actual = (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash
    if ($actual -ne $Expected.ToUpperInvariant()) {
        throw "SHA256 校验失败：$Path`n期望：$Expected`n实际：$actual"
    }
}

try {
    if (-not (Test-Path -LiteralPath $StatePath)) { throw '缺少 tools/update-state.json。' }
    $state = Get-Content -LiteralPath $StatePath -Raw -Encoding UTF8 | ConvertFrom-Json
    if (-not $state.ffmpeg) { throw 'update-state.json 中没有 FFmpeg 资产记录。' }

    $ffmpegTarget = Join-Path $Root 'ffmpeg.exe'
    $ffprobeTarget = Join-Path $Root 'ffprobe.exe'
    if (-not $Force -and (Test-Path -LiteralPath $ffmpegTarget) -and (Test-Path -LiteralPath $ffprobeTarget)) {
        Assert-Hash $ffmpegTarget $state.ffmpeg.ffmpeg_sha256
        Assert-Hash $ffprobeTarget $state.ffmpeg.ffprobe_sha256
        Write-Host "FFmpeg $($state.ffmpeg.version) 已安装且校验通过。" -ForegroundColor Green
        return
    }

    New-Item -ItemType Directory -Path $Downloads -Force | Out-Null
    $archive = Assert-UnderProject (Join-Path $Downloads 'ffmpeg-release-essentials.zip')
    if (-not (Test-Path -LiteralPath $archive)) {
        Write-Host "下载 FFmpeg $($state.ffmpeg.version) 到项目更新缓存……"
        Invoke-WebRequest -Uri $state.ffmpeg.source_url -OutFile $archive
    } else {
        Write-Host '复用项目更新缓存中的 FFmpeg 压缩包。'
    }
    Assert-Hash $archive $state.ffmpeg.archive_sha256

    $extract = Assert-UnderProject $ExtractRoot
    if (Test-Path -LiteralPath $extract) { Remove-Item -LiteralPath $extract -Recurse -Force }
    New-Item -ItemType Directory -Path $extract -Force | Out-Null
    & tar.exe -xf $archive -C $extract
    if ($LASTEXITCODE -ne 0) { throw "FFmpeg 解压失败，tar 退出码：$LASTEXITCODE" }

    $ffmpegSource = Get-ChildItem -LiteralPath $extract -Recurse -File -Filter 'ffmpeg.exe' | Select-Object -First 1
    $ffprobeSource = Get-ChildItem -LiteralPath $extract -Recurse -File -Filter 'ffprobe.exe' | Select-Object -First 1
    if (-not $ffmpegSource -or -not $ffprobeSource) { throw 'FFmpeg 压缩包结构不完整。' }

    Copy-Item -LiteralPath $ffmpegSource.FullName -Destination $ffmpegTarget -Force
    Copy-Item -LiteralPath $ffprobeSource.FullName -Destination $ffprobeTarget -Force
    $packageRoot = $ffmpegSource.Directory.Parent.FullName
    foreach ($item in @(
        @{ Source = 'LICENSE'; Destination = 'FFmpeg-LICENSE.txt' },
        @{ Source = 'README.txt'; Destination = 'FFmpeg-README.md' }
    )) {
        $source = Join-Path $packageRoot $item.Source
        if (Test-Path -LiteralPath $source) {
            Copy-Item -LiteralPath $source -Destination (Join-Path $Root $item.Destination) -Force
        }
    }

    Assert-Hash $ffmpegTarget $state.ffmpeg.ffmpeg_sha256
    Assert-Hash $ffprobeTarget $state.ffmpeg.ffprobe_sha256
    Write-Host "FFmpeg $($state.ffmpeg.version) 已安装到 CapsWriter 项目目录。" -ForegroundColor Green
    Write-Host '未修改系统 PATH，也未写入 C 盘运行时目录。'
} finally {
    if (-not $NoPause) { [void](Read-Host '按 Enter 关闭') }
}
