[CmdletBinding()]
param(
    [string]$TargetDir = (Join-Path $env:USERPROFILE ".gemini\config\plugins\flow-video-director"),
    [switch]$DryRun
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$SourceDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$ItemsToSync = @(
    "plugin.json",
    "README.md",
    "assets",
    "rules",
    "skills",
    "schemas"
)

if (-not (Test-Path (Join-Path $SourceDir "plugin.json"))) {
    throw "Source plugin.json not found under $SourceDir"
}

Write-Host "[flow-video-director sync] Source : $SourceDir"
Write-Host "[flow-video-director sync] Target : $TargetDir"

if ($DryRun) {
    Write-Host "[DRY RUN] Would mirror: $($ItemsToSync -join ', ')"
    exit 0
}

if (-not (Test-Path $TargetDir)) {
    New-Item -ItemType Directory -Path $TargetDir -Force | Out-Null
}

foreach ($item in $ItemsToSync) {
    $srcPath = Join-Path $SourceDir $item
    $dstPath = Join-Path $TargetDir $item
    if (-not (Test-Path $srcPath)) {
        Write-Warning "Skipping missing item: $item"
        continue
    }

    if (Test-Path $srcPath -PathType Container) {
        if (Test-Path $dstPath) {
            Remove-Item -Path $dstPath -Recurse -Force
        }
        Copy-Item -Path $srcPath -Destination $dstPath -Recurse -Force
        Get-ChildItem -Path $dstPath -Recurse -Directory -Filter "__pycache__" -ErrorAction SilentlyContinue |
            Remove-Item -Recurse -Force
        Get-ChildItem -Path $dstPath -Recurse -File -Include "*.pyc","*.pyo" -ErrorAction SilentlyContinue |
            Remove-Item -Force
    } else {
        Copy-Item -Path $srcPath -Destination $dstPath -Force
    }
}

Write-Host "[SYNC OK] Mirrored flow-video-director to $TargetDir"
Write-Host "Manage in Antigravity Customizations: [flow-video-director](customization://flow-video-director)"
