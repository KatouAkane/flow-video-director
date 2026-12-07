[CmdletBinding()]
param(
    [string]$ToolsRoot = ("d:\ai\gemini\" + [char]0x89C6 + [char]0x9891 + "\.tools"),
    [switch]$CheckOnly
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

Write-Host "=== Flow Video Director - Windows RTX 5070 Laptop Toolchain Check ==="
Write-Host "ToolsRoot: $ToolsRoot"

$FfmpegDir = Join-Path $ToolsRoot "ffmpeg"
$EsrganDir = Join-Path $ToolsRoot "realesrgan"
$FfmpegExe = Join-Path $FfmpegDir "ffmpeg.exe"
$EsrganExe = Join-Path $EsrganDir "realesrgan-ncnn-vulkan.exe"

function Test-NvidiaGpu {
    $smi = Get-Command "nvidia-smi" -ErrorAction SilentlyContinue
    if ($smi) {
        $info = & nvidia-smi --query-gpu=name,memory.total,driver_version --format=csv,noheader 2>$null
        Write-Host "[GPU] $info"
    } else {
        Write-Warning "[GPU] nvidia-smi not found on PATH."
    }
}

Test-NvidiaGpu

$sysFfmpeg = Get-Command "ffmpeg" -ErrorAction SilentlyContinue
if (Test-Path $FfmpegExe) {
    Write-Host "[OK] Portable FFmpeg: $FfmpegExe"
} elseif ($sysFfmpeg) {
    Write-Host "[OK] System FFmpeg: $($sysFfmpeg.Source)"
} else {
    Write-Warning "[MISS] FFmpeg not yet installed at $FfmpegExe"
}

if (Test-Path $EsrganExe) {
    Write-Host "[OK] Real-ESRGAN Vulkan CLI: $EsrganExe"
} else {
    Write-Warning "[MISS] Real-ESRGAN Vulkan CLI not yet installed at $EsrganExe"
}

if ($CheckOnly) {
    exit 0
}

New-Item -ItemType Directory -Path $FfmpegDir -Force | Out-Null
New-Item -ItemType Directory -Path $EsrganDir -Force | Out-Null

if (-not (Test-Path $FfmpegExe) -and -not $sysFfmpeg) {
    $ffZip = Join-Path $ToolsRoot "ffmpeg-release-essentials.zip"
    $ffUrl = "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip"
    Write-Host "[DL] Downloading portable FFmpeg (NVENC enabled) from $ffUrl ..."
    Invoke-WebRequest -Uri $ffUrl -OutFile $ffZip -UseBasicParsing
    $extractTmp = Join-Path $ToolsRoot "_ff_extract"
    if (Test-Path $extractTmp) { Remove-Item $extractTmp -Recurse -Force }
    Expand-Archive -Path $ffZip -DestinationPath $extractTmp -Force
    $binFiles = Get-ChildItem -Path $extractTmp -Recurse -Include "ffmpeg.exe","ffprobe.exe"
    foreach ($bf in $binFiles) {
        Copy-Item -Path $bf.FullName -Destination (Join-Path $FfmpegDir $bf.Name) -Force
    }
    Remove-Item $extractTmp -Recurse -Force
    Remove-Item $ffZip -Force
    Write-Host "[OK] Installed portable FFmpeg to $FfmpegDir"
}

if (-not (Test-Path $EsrganExe)) {
    $esZip = Join-Path $ToolsRoot "realesrgan-ncnn-vulkan.zip"
    $esUrl = "https://github.com/xinntao/Real-ESRGAN/releases/download/v0.2.5.0/realesrgan-ncnn-vulkan-20220424-windows.zip"
    Write-Host "[DL] Downloading realesrgan-ncnn-vulkan (MIT) from $esUrl ..."
    Invoke-WebRequest -Uri $esUrl -OutFile $esZip -UseBasicParsing
    Expand-Archive -Path $esZip -DestinationPath $EsrganDir -Force
    Remove-Item $esZip -Force
    Write-Host "[OK] Installed realesrgan-ncnn-vulkan (use -t 256 for 8GB VRAM safety) to $EsrganDir"
}

Write-Host "=== Setup Complete ==="
