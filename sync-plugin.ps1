[CmdletBinding()]
param(
    [string]$TargetDir = (Join-Path $env:USERPROFILE ".gemini\config\plugins\flow-video-director"),
    [switch]$DryRun
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

function Resolve-NormalizedPath {
    param([Parameter(Mandatory = $true)][string]$PathValue)
    $expanded = [Environment]::ExpandEnvironmentVariables($PathValue)
    $full = [System.IO.Path]::GetFullPath($expanded)
    $root = [System.IO.Path]::GetPathRoot($full)
    if ($full.Length -gt $root.Length) {
        $full = $full.TrimEnd('\', '/')
    }
    return $full
}

function Test-PathOverlap {
    param(
        [Parameter(Mandatory = $true)][string]$PathA,
        [Parameter(Mandatory = $true)][string]$PathB
    )
    $a = $PathA.TrimEnd('\', '/')
    $b = $PathB.TrimEnd('\', '/')
    if ($a -ieq $b) { return $true }
    if ($a.StartsWith($b + '\', [System.StringComparison]::OrdinalIgnoreCase)) { return $true }
    if ($b.StartsWith($a + '\', [System.StringComparison]::OrdinalIgnoreCase)) { return $true }
    return $false
}

$SourceDir = Resolve-NormalizedPath (Split-Path -Parent $MyInvocation.MyCommand.Path)
if ([string]::IsNullOrWhiteSpace($TargetDir)) {
    throw "TargetDir cannot be empty."
}
$TargetFull = Resolve-NormalizedPath $TargetDir

$ItemsToSync = @(
    "plugin.json",
    "README.md",
    "LICENSE",
    "setup_tools.ps1",
    "assets",
    "rules",
    "skills",
    "schemas"
)

$SourcePluginJson = Join-Path $SourceDir "plugin.json"
if (-not (Test-Path $SourcePluginJson -PathType Leaf)) {
    throw "Source plugin.json not found under $SourceDir"
}
$SourceManifest = Get-Content -Path $SourcePluginJson -Raw -Encoding UTF8 | ConvertFrom-Json
if ($SourceManifest.name -ne "flow-video-director") {
    throw "Unexpected source plugin name '$($SourceManifest.name)' under $SourceDir"
}

# Safety Gate 1: Target must never equal or overlap the source repository
if (Test-PathOverlap -PathA $SourceDir -PathB $TargetFull) {
    throw "Refusing to sync: TargetDir '$TargetFull' overlaps SourceDir '$SourceDir'."
}

# Safety Gate 2: Target must be a valid flow-video-director deployment directory
$TargetRoot = [System.IO.Path]::GetPathRoot($TargetFull)
if ($TargetFull -ieq $TargetRoot) {
    throw "Refusing to sync to filesystem root '$TargetFull'."
}
$TargetLeaf = Split-Path -Leaf $TargetFull
if ($TargetLeaf -ine "flow-video-director") {
    throw "Refusing to sync: TargetDir leaf name must be 'flow-video-director', got '$TargetLeaf' ($TargetFull)."
}
if (Test-Path $TargetFull) {
    if (-not (Test-Path $TargetFull -PathType Container)) {
        throw "Refusing to sync: TargetDir '$TargetFull' exists and is not a directory."
    }
    $existingEntries = @(Get-ChildItem -Path $TargetFull -Force -ErrorAction SilentlyContinue)
    if ($existingEntries.Count -gt 0) {
        $targetPluginJson = Join-Path $TargetFull "plugin.json"
        if (-not (Test-Path $targetPluginJson -PathType Leaf)) {
            throw "Refusing to overwrite non-empty directory '$TargetFull' lacking flow-video-director plugin.json."
        }
        $targetManifest = Get-Content -Path $targetPluginJson -Raw -Encoding UTF8 | ConvertFrom-Json
        if ($targetManifest.name -ne "flow-video-director") {
            throw "Refusing to overwrite directory '$TargetFull' belonging to plugin '$($targetManifest.name)'."
        }
    }
}

foreach ($item in $ItemsToSync) {
    $srcCheck = Join-Path $SourceDir $item
    if (-not (Test-Path $srcCheck)) {
        throw "Required sync item missing in source repo: $srcCheck"
    }
}

Write-Host "[flow-video-director sync] Source : $SourceDir"
Write-Host "[flow-video-director sync] Target : $TargetFull"

if ($DryRun) {
    Write-Host "[DRY RUN] Validated target safety. Would mirror: $($ItemsToSync -join ', ')"
    exit 0
}

# Stage-before-replace: build complete clean mirror in sibling staging directory first
$TargetParent = Split-Path -Parent $TargetFull
if (-not (Test-Path $TargetParent)) {
    New-Item -ItemType Directory -Path $TargetParent -Force | Out-Null
}
$StageDir = Join-Path $TargetParent (".flow-video-director.stage." + [guid]::NewGuid().ToString("N"))

try {
    New-Item -ItemType Directory -Path $StageDir -Force | Out-Null
    foreach ($item in $ItemsToSync) {
        $srcPath = Join-Path $SourceDir $item
        $stagePath = Join-Path $StageDir $item
        if (Test-Path $srcPath -PathType Container) {
            Copy-Item -Path $srcPath -Destination $stagePath -Recurse -Force
            Get-ChildItem -Path $stagePath -Recurse -Directory -Filter "__pycache__" -ErrorAction SilentlyContinue |
                Remove-Item -Recurse -Force
            Get-ChildItem -Path $stagePath -Recurse -File -Include "*.pyc", "*.pyo" -ErrorAction SilentlyContinue |
                Remove-Item -Force
        } else {
            Copy-Item -Path $srcPath -Destination $stagePath -Force
        }
    }

    if (-not (Test-Path (Join-Path $StageDir "plugin.json") -PathType Leaf)) {
        throw "Staging verification failed: plugin.json missing in $StageDir"
    }

    if (-not (Test-Path $TargetFull)) {
        New-Item -ItemType Directory -Path $TargetFull -Force | Out-Null
    }

    # Remove stale entries in target that are not in the synced manifest
    $allowedSet = New-Object 'System.Collections.Generic.HashSet[string]' ([System.StringComparer]::OrdinalIgnoreCase)
    foreach ($item in $ItemsToSync) { [void]$allowedSet.Add($item) }
    foreach ($existing in (Get-ChildItem -Path $TargetFull -Force -ErrorAction SilentlyContinue)) {
        if (-not $allowedSet.Contains($existing.Name)) {
            Remove-Item -Path $existing.FullName -Recurse -Force
        }
    }

    # Replace verified items from staging into target
    foreach ($item in $ItemsToSync) {
        $stagePath = Join-Path $StageDir $item
        $dstPath = Join-Path $TargetFull $item
        if (Test-Path $dstPath) {
            Remove-Item -Path $dstPath -Recurse -Force
        }
        Move-Item -Path $stagePath -Destination $dstPath -Force
    }
} finally {
    if (Test-Path $StageDir) {
        Remove-Item -Path $StageDir -Recurse -Force -ErrorAction SilentlyContinue
    }
}

Write-Host "[SYNC OK] Mirrored flow-video-director to $TargetFull"
Write-Host "Manage in Antigravity Customizations: [flow-video-director](customization://flow-video-director)"
