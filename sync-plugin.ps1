[CmdletBinding()]
param(
    [string]$TargetDir = (Join-Path $env:USERPROFILE ".gemini\config\plugins\flow-video-director"),
    [switch]$DryRun
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

if (-not ([System.Management.Automation.PSTypeName]'FlowPluginSyncNative').Type) {
    Add-Type -TypeDefinition @"
using System;
using System.ComponentModel;
using System.Runtime.InteropServices;
using System.Text;
using Microsoft.Win32.SafeHandles;

public sealed class FlowPathIdentity {
    public uint VolumeSerialNumber { get; set; }
    public uint FileIndexHigh { get; set; }
    public uint FileIndexLow { get; set; }
    public string FinalPath { get; set; }
    public bool IsReparsePoint { get; set; }
    public bool IsDirectory { get; set; }
    public string Key {
        get { return VolumeSerialNumber + ":" + FileIndexHigh + ":" + FileIndexLow; }
    }
}

public static class FlowPluginSyncNative {
    private const uint FILE_SHARE_READ = 0x00000001;
    private const uint FILE_SHARE_WRITE = 0x00000002;
    private const uint FILE_SHARE_DELETE = 0x00000004;
    private const uint OPEN_EXISTING = 3;
    private const uint FILE_FLAG_BACKUP_SEMANTICS = 0x02000000;
    private const uint VOLUME_NAME_DOS = 0x0;
    private const uint INVALID_FILE_ATTRIBUTES = 0xFFFFFFFF;
    private const uint FILE_ATTRIBUTE_DIRECTORY = 0x00000010;
    private const uint FILE_ATTRIBUTE_REPARSE_POINT = 0x00000400;

    [StructLayout(LayoutKind.Sequential)]
    private struct FILETIME {
        public uint dwLowDateTime;
        public uint dwHighDateTime;
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct BY_HANDLE_FILE_INFORMATION {
        public uint FileAttributes;
        public FILETIME CreationTime;
        public FILETIME LastAccessTime;
        public FILETIME LastWriteTime;
        public uint VolumeSerialNumber;
        public uint FileSizeHigh;
        public uint FileSizeLow;
        public uint NumberOfLinks;
        public uint FileIndexHigh;
        public uint FileIndexLow;
    }

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern SafeFileHandle CreateFileW(
        string lpFileName,
        uint dwDesiredAccess,
        uint dwShareMode,
        IntPtr lpSecurityAttributes,
        uint dwCreationDisposition,
        uint dwFlagsAndAttributes,
        IntPtr hTemplateFile
    );

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool GetFileInformationByHandle(
        SafeFileHandle hFile,
        out BY_HANDLE_FILE_INFORMATION lpFileInformation
    );

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern uint GetFinalPathNameByHandleW(
        SafeFileHandle hFile,
        StringBuilder lpszFilePath,
        uint cchFilePath,
        uint dwFlags
    );

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern uint GetFileAttributesW(string lpFileName);

    public static uint GetRawAttributes(string path) {
        return GetFileAttributesW(path);
    }

    public static bool IsInvalidAttributes(uint attrs) {
        return attrs == INVALID_FILE_ATTRIBUTES;
    }

    public static FlowPathIdentity GetPathIdentity(string path) {
        uint rawAttrs = GetFileAttributesW(path);
        if (rawAttrs == INVALID_FILE_ATTRIBUTES) {
            int err = Marshal.GetLastWin32Error();
            throw new Win32Exception(err, "Cannot query attributes for path '" + path + "' (Win32 error " + err + ").");
        }
        bool isReparse = (rawAttrs & FILE_ATTRIBUTE_REPARSE_POINT) != 0;

        using (SafeFileHandle handle = CreateFileW(
            path,
            0,
            FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
            IntPtr.Zero,
            OPEN_EXISTING,
            FILE_FLAG_BACKUP_SEMANTICS,
            IntPtr.Zero)) {
            if (handle.IsInvalid) {
                int err = Marshal.GetLastWin32Error();
                throw new Win32Exception(err, "Cannot open handle to resolve real identity for '" + path + "' (Win32 error " + err + ").");
            }

            BY_HANDLE_FILE_INFORMATION info;
            if (!GetFileInformationByHandle(handle, out info)) {
                int err = Marshal.GetLastWin32Error();
                throw new Win32Exception(err, "GetFileInformationByHandle failed for '" + path + "' (Win32 error " + err + ").");
            }

            uint needed = GetFinalPathNameByHandleW(handle, null, 0, VOLUME_NAME_DOS);
            if (needed == 0) {
                int err = Marshal.GetLastWin32Error();
                throw new Win32Exception(err, "GetFinalPathNameByHandleW failed for '" + path + "' (Win32 error " + err + ").");
            }

            StringBuilder sb = new StringBuilder((int)needed + 2);
            uint written = GetFinalPathNameByHandleW(handle, sb, (uint)sb.Capacity, VOLUME_NAME_DOS);
            if (written == 0 || written >= sb.Capacity) {
                int err = Marshal.GetLastWin32Error();
                throw new Win32Exception(err, "GetFinalPathNameByHandleW read failed for '" + path + "' (Win32 error " + err + ").");
            }

            string finalPath = sb.ToString();
            if (finalPath.StartsWith(@"\\?\UNC\", StringComparison.OrdinalIgnoreCase)) {
                finalPath = @"\\" + finalPath.Substring(8);
            } else if (finalPath.StartsWith(@"\\?\", StringComparison.Ordinal)) {
                finalPath = finalPath.Substring(4);
            }

            string root = System.IO.Path.GetPathRoot(finalPath);
            if (!string.IsNullOrEmpty(root) && finalPath.Length > root.Length) {
                finalPath = finalPath.TrimEnd('\\', '/');
            }

            return new FlowPathIdentity {
                VolumeSerialNumber = info.VolumeSerialNumber,
                FileIndexHigh = info.FileIndexHigh,
                FileIndexLow = info.FileIndexLow,
                FinalPath = finalPath,
                IsReparsePoint = isReparse,
                IsDirectory = (info.FileAttributes & FILE_ATTRIBUTE_DIRECTORY) != 0
            };
        }
    }
}
"@
}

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

function Get-RealAncestorChain {
    param([Parameter(Mandatory = $true)][string]$PathValue)
    $normalized = Resolve-NormalizedPath $PathValue
    $curr = $normalized
    $tail = New-Object 'System.Collections.Generic.List[string]'

    while (-not [string]::IsNullOrEmpty($curr)) {
        $attrs = [FlowPluginSyncNative]::GetRawAttributes($curr)
        if (-not [FlowPluginSyncNative]::IsInvalidAttributes($attrs)) {
            break
        }
        $leaf = [System.IO.Path]::GetFileName($curr)
        $parent = [System.IO.Path]::GetDirectoryName($curr)
        if ([string]::IsNullOrEmpty($parent) -or ($parent -ieq $curr)) {
            throw "Unable to determine real directory identity: root does not exist for '$PathValue'."
        }
        $tail.Add($leaf)
        $curr = $parent
    }

    $existingId = [FlowPluginSyncNative]::GetPathIdentity($curr)
    if (($tail.Count -gt 0) -and (-not $existingId.IsDirectory)) {
        throw "Refusing to sync: ancestor '$curr' of '$PathValue' is not a directory."
    }

    $canonical = $existingId.FinalPath
    for ($i = $tail.Count - 1; $i -ge 0; $i--) {
        $canonical = Join-Path $canonical $tail[$i]
    }
    $canonical = Resolve-NormalizedPath $canonical

    $ancestorKeys = New-Object 'System.Collections.Generic.HashSet[string]' ([System.StringComparer]::Ordinal)
    $walk = $existingId.FinalPath
    while (-not [string]::IsNullOrEmpty($walk)) {
        $walkId = [FlowPluginSyncNative]::GetPathIdentity($walk)
        [void]$ancestorKeys.Add($walkId.Key)
        $parent = [System.IO.Path]::GetDirectoryName($walk)
        if ([string]::IsNullOrEmpty($parent) -or ($parent -ieq $walk)) {
            break
        }
        $walk = $parent
    }

    return [pscustomobject]@{
        InputPath            = $normalized
        CanonicalPath        = $canonical
        ExistingPath         = $curr
        ExistingIdentity     = $existingId
        AncestorKeys         = $ancestorKeys
        TargetExists         = ($tail.Count -eq 0)
        TargetIsReparsePoint = (($tail.Count -eq 0) -and $existingId.IsReparsePoint)
        TargetIsDirectory    = (($tail.Count -eq 0) -and $existingId.IsDirectory)
    }
}

function Assert-ValidTargetDirectory {
    param(
        [Parameter(Mandatory = $true)][string]$CanonicalTarget,
        [Parameter(Mandatory = $true)][string]$DisplayTarget
    )
    if (Test-Path -LiteralPath $CanonicalTarget) {
        if (-not (Test-Path -LiteralPath $CanonicalTarget -PathType Container)) {
            throw "Refusing to sync: TargetDir '$DisplayTarget' exists and is not a directory."
        }
        $existingEntries = @(Get-ChildItem -LiteralPath $CanonicalTarget -Force -ErrorAction SilentlyContinue)
        if ($existingEntries.Count -gt 0) {
            $targetPluginJson = Join-Path $CanonicalTarget "plugin.json"
            if (-not (Test-Path -LiteralPath $targetPluginJson -PathType Leaf)) {
                throw "Refusing to overwrite non-empty directory '$DisplayTarget' lacking flow-video-director plugin.json."
            }
            $targetManifest = Get-Content -LiteralPath $targetPluginJson -Raw -Encoding UTF8 | ConvertFrom-Json
            if ($targetManifest.name -ne "flow-video-director") {
                throw "Refusing to overwrite directory '$DisplayTarget' belonging to plugin '$($targetManifest.name)'."
            }
        }
    }
}

function Move-DirectoryWithRetry {
    param(
        [Parameter(Mandatory = $true)][string]$SourcePath,
        [Parameter(Mandatory = $true)][string]$DestinationPath,
        [int]$Attempts = 3,
        [int]$DelayMs = 120
    )
    for ($i = 1; $i -le $Attempts; $i++) {
        try {
            [System.IO.Directory]::Move($SourcePath, $DestinationPath)
            return
        } catch {
            if ($i -ge $Attempts) { throw }
            Start-Sleep -Milliseconds $DelayMs
        }
    }
}

function Move-EntryWithRetry {
    param(
        [Parameter(Mandatory = $true)][string]$SourcePath,
        [Parameter(Mandatory = $true)][string]$DestinationPath,
        [int]$Attempts = 3,
        [int]$DelayMs = 100
    )
    $isDir = Test-Path -LiteralPath $SourcePath -PathType Container
    for ($i = 1; $i -le $Attempts; $i++) {
        try {
            if ($isDir) {
                [System.IO.Directory]::Move($SourcePath, $DestinationPath)
            } else {
                [System.IO.File]::Move($SourcePath, $DestinationPath)
            }
            return
        } catch {
            if ($i -ge $Attempts) { throw }
            Start-Sleep -Milliseconds $DelayMs
        }
    }
}

function Get-TargetMutexName {
    param([Parameter(Mandatory = $true)][string]$CanonicalTarget)
    $sha = [System.Security.Cryptography.SHA256]::Create()
    try {
        $bytes = [System.Text.Encoding]::UTF8.GetBytes($CanonicalTarget.ToLowerInvariant())
        $hash = ($sha.ComputeHash($bytes) | ForEach-Object { $_.ToString("x2") }) -join ""
        return "Local\flow-video-director-sync-" + $hash.Substring(0, 32)
    } finally {
        $sha.Dispose()
    }
}

$SourceDirRaw = Resolve-NormalizedPath (Split-Path -Parent $MyInvocation.MyCommand.Path)
if ([string]::IsNullOrWhiteSpace($TargetDir)) {
    throw "TargetDir cannot be empty."
}
$TargetFullRaw = Resolve-NormalizedPath $TargetDir

$SourceInfo = Get-RealAncestorChain -PathValue $SourceDirRaw
if (-not $SourceInfo.TargetExists -or -not $SourceInfo.TargetIsDirectory) {
    throw "Unable to verify source directory identity for '$SourceDirRaw'."
}
$SourceDir = $SourceInfo.CanonicalPath

$TargetInfo = Get-RealAncestorChain -PathValue $TargetFullRaw
$TargetFull = $TargetInfo.CanonicalPath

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
if (-not (Test-Path -LiteralPath $SourcePluginJson -PathType Leaf)) {
    throw "Source plugin.json not found under $SourceDir"
}
$SourceManifest = Get-Content -LiteralPath $SourcePluginJson -Raw -Encoding UTF8 | ConvertFrom-Json
if ($SourceManifest.name -ne "flow-video-director") {
    throw "Unexpected source plugin name '$($SourceManifest.name)' under $SourceDir"
}

# Safety Gate 1: Target must never equal or overlap source by real OS directory identity or canonical path
$identityOverlap = $TargetInfo.AncestorKeys.Contains($SourceInfo.ExistingIdentity.Key)
if (-not $identityOverlap -and $TargetInfo.TargetExists) {
    $identityOverlap = $SourceInfo.AncestorKeys.Contains($TargetInfo.ExistingIdentity.Key)
}
if ($identityOverlap `
    -or (Test-PathOverlap -PathA $SourceDir -PathB $TargetFull) `
    -or (Test-PathOverlap -PathA $SourceDirRaw -PathB $TargetFullRaw)) {
    throw "Refusing to sync: TargetDir '$TargetFullRaw' (real: '$TargetFull') overlaps SourceDir '$SourceDir' by directory identity."
}
if ($TargetInfo.TargetIsReparsePoint) {
    throw "Refusing to sync: TargetDir '$TargetFullRaw' is a symlink or Windows junction (real: '$TargetFull'). Pass the real target directory."
}

# Safety Gate 2: Target must be a valid flow-video-director deployment directory
foreach ($candidate in @($TargetFullRaw, $TargetFull)) {
    $root = [System.IO.Path]::GetPathRoot($candidate)
    if ($candidate -ieq $root) {
        throw "Refusing to sync to filesystem root '$candidate'."
    }
    $leaf = Split-Path -Leaf $candidate
    if ($leaf -ine "flow-video-director") {
        throw "Refusing to sync: TargetDir leaf name must be 'flow-video-director', got '$leaf' ($candidate)."
    }
}
Assert-ValidTargetDirectory -CanonicalTarget $TargetFull -DisplayTarget $TargetFullRaw

foreach ($item in $ItemsToSync) {
    $srcCheck = Join-Path $SourceDir $item
    if (-not (Test-Path -LiteralPath $srcCheck)) {
        throw "Required sync item missing in source repo: $srcCheck"
    }
}

Write-Host "[flow-video-director sync] Source : $SourceDir"
Write-Host "[flow-video-director sync] Target : $TargetFull"

if ($DryRun) {
    Write-Host "[DRY RUN] Validated real directory identity & target safety. Would mirror: $($ItemsToSync -join ', ')"
    exit 0
}

# Mutual exclusion per canonical target + atomic whole-directory swap with rollback
$TargetParent = Split-Path -Parent $TargetFull
$mutexName = Get-TargetMutexName -CanonicalTarget $TargetFull
$mutex = New-Object System.Threading.Mutex($false, $mutexName)
$mutexAcquired = $false
$lockStream = $null
$lockFile = $null
$StageDir = $null
$BackupDir = $null
$movedOldToBackup = $false
$movedStageToTarget = $false

try {
    try {
        $mutexAcquired = $mutex.WaitOne(0)
    } catch [System.Threading.AbandonedMutexException] {
        $mutexAcquired = $true
    }
    if (-not $mutexAcquired) {
        throw "Refusing concurrent sync: another sync operation already holds lock for '$TargetFull'."
    }

    if (-not (Test-Path -LiteralPath $TargetParent)) {
        New-Item -ItemType Directory -Path $TargetParent -Force | Out-Null
    }
    $lockFile = Join-Path $TargetParent ".flow-video-director.sync.lock"
    try {
        $lockStream = [System.IO.File]::Open(
            $lockFile,
            [System.IO.FileMode]::OpenOrCreate,
            [System.IO.FileAccess]::ReadWrite,
            [System.IO.FileShare]::None
        )
    } catch {
        throw "Refusing concurrent sync: unable to acquire exclusive lock file '$lockFile': $($_.Exception.Message)"
    }

    # Re-validate target identity & manifest under lock to prevent TOCTOU races
    $LockedTargetInfo = Get-RealAncestorChain -PathValue $TargetFull
    if ($LockedTargetInfo.TargetIsReparsePoint) {
        throw "Refusing to sync: TargetDir '$TargetFull' became a symlink or junction."
    }
    if ($LockedTargetInfo.AncestorKeys.Contains($SourceInfo.ExistingIdentity.Key) `
        -or ($LockedTargetInfo.TargetExists -and $SourceInfo.AncestorKeys.Contains($LockedTargetInfo.ExistingIdentity.Key)) `
        -or (Test-PathOverlap -PathA $SourceDir -PathB $LockedTargetInfo.CanonicalPath)) {
        throw "Refusing to sync: TargetDir '$TargetFull' overlaps SourceDir '$SourceDir' under lock."
    }
    Assert-ValidTargetDirectory -CanonicalTarget $TargetFull -DisplayTarget $TargetFull

    $runId = [guid]::NewGuid().ToString("N")
    $StageDir = Join-Path $TargetParent (".flow-video-director.stage." + $runId)
    $BackupDir = Join-Path $TargetParent (".flow-video-director.backup." + $runId)

    New-Item -ItemType Directory -Path $StageDir -Force | Out-Null
    foreach ($item in $ItemsToSync) {
        $srcPath = Join-Path $SourceDir $item
        $stagePath = Join-Path $StageDir $item
        if (Test-Path -LiteralPath $srcPath -PathType Container) {
            Copy-Item -LiteralPath $srcPath -Destination $stagePath -Recurse -Force
            Get-ChildItem -LiteralPath $stagePath -Recurse -Directory -Filter "__pycache__" -ErrorAction SilentlyContinue |
                Remove-Item -Recurse -Force
            Get-ChildItem -LiteralPath $stagePath -Recurse -File -ErrorAction SilentlyContinue |
                Where-Object { $_.Extension -in @(".pyc", ".pyo") } |
                Remove-Item -Force
        } else {
            Copy-Item -LiteralPath $srcPath -Destination $stagePath -Force
        }
    }

    foreach ($item in $ItemsToSync) {
        if (-not (Test-Path -LiteralPath (Join-Path $StageDir $item))) {
            throw "Staging verification failed: '$item' missing in $StageDir"
        }
    }
    $stageManifest = Get-Content -LiteralPath (Join-Path $StageDir "plugin.json") -Raw -Encoding UTF8 | ConvertFrom-Json
    if ($stageManifest.name -ne "flow-video-director") {
        throw "Staging verification failed: unexpected plugin.json name '$($stageManifest.name)'."
    }

    # Swap: prefer atomic whole-directory rename; if host holds a watch handle on $TargetFull itself,
    # fall back to transactional child-entry swap (move all old entries to $BackupDir, move staged entries in, full rollback on error).
    if (-not (Test-Path -LiteralPath $TargetFull)) {
        Move-DirectoryWithRetry -SourcePath $StageDir -DestinationPath $TargetFull -Attempts 3 -DelayMs 100
        $movedStageToTarget = $true
    } else {
        $wholeDirBlocked = $false
        try {
            Move-DirectoryWithRetry -SourcePath $TargetFull -DestinationPath $BackupDir -Attempts 2 -DelayMs 80
            $movedOldToBackup = $true
        } catch [System.IO.IOException], [System.UnauthorizedAccessException] {
            $wholeDirBlocked = $true
        }

        if ($movedOldToBackup) {
            try {
                Move-DirectoryWithRetry -SourcePath $StageDir -DestinationPath $TargetFull -Attempts 3 -DelayMs 100
                $movedStageToTarget = $true
            } catch {
                $swapError = $_
                if ((Test-Path -LiteralPath $BackupDir) -and (-not (Test-Path -LiteralPath $TargetFull))) {
                    try {
                        Move-DirectoryWithRetry -SourcePath $BackupDir -DestinationPath $TargetFull -Attempts 5 -DelayMs 150
                        $movedOldToBackup = $false
                    } catch {
                        throw "Sync swap failed ($($swapError.Exception.Message)) and rollback from '$BackupDir' also failed ($($_.Exception.Message))."
                    }
                }
                throw $swapError
            }
            if ($movedStageToTarget -and $movedOldToBackup -and (Test-Path -LiteralPath $BackupDir)) {
                Remove-Item -LiteralPath $BackupDir -Recurse -Force -ErrorAction SilentlyContinue
            }
        } elseif ($wholeDirBlocked) {
            New-Item -ItemType Directory -Path $BackupDir -Force | Out-Null
            $backedUp = New-Object 'System.Collections.Generic.List[object]'
            $installed = New-Object 'System.Collections.Generic.List[object]'
            try {
                foreach ($existing in @(Get-ChildItem -LiteralPath $TargetFull -Force)) {
                    $bPath = Join-Path $BackupDir $existing.Name
                    Move-EntryWithRetry -SourcePath $existing.FullName -DestinationPath $bPath -Attempts 2 -DelayMs 80
                    $backedUp.Add([pscustomobject]@{ Name = $existing.Name; TargetPath = $existing.FullName; BackupPath = $bPath })
                }
                foreach ($item in $ItemsToSync) {
                    $sPath = Join-Path $StageDir $item
                    $dPath = Join-Path $TargetFull $item
                    Move-EntryWithRetry -SourcePath $sPath -DestinationPath $dPath -Attempts 3 -DelayMs 100
                    $installed.Add([pscustomobject]@{ Name = $item; TargetPath = $dPath; StagePath = $sPath })
                }
                foreach ($item in $ItemsToSync) {
                    if (-not (Test-Path -LiteralPath (Join-Path $TargetFull $item))) {
                        throw "Post-swap verification failed: '$item' missing in $TargetFull"
                    }
                }
                $movedStageToTarget = $true
            } catch {
                $txError = $_
                for ($i = $installed.Count - 1; $i -ge 0; $i--) {
                    $rec = $installed[$i]
                    if (Test-Path -LiteralPath $rec.TargetPath) {
                        try {
                            Move-EntryWithRetry -SourcePath $rec.TargetPath -DestinationPath $rec.StagePath -Attempts 5 -DelayMs 120
                        } catch {}
                    }
                }
                for ($i = $backedUp.Count - 1; $i -ge 0; $i--) {
                    $rec = $backedUp[$i]
                    if (Test-Path -LiteralPath $rec.BackupPath) {
                        try {
                            Move-EntryWithRetry -SourcePath $rec.BackupPath -DestinationPath $rec.TargetPath -Attempts 5 -DelayMs 120
                        } catch {
                            throw "Transactional sync failed ($($txError.Exception.Message)) and rollback of '$($rec.Name)' failed ($($_.Exception.Message))."
                        }
                    }
                }
                if (Test-Path -LiteralPath $BackupDir) {
                    Remove-Item -LiteralPath $BackupDir -Recurse -Force -ErrorAction SilentlyContinue
                }
                throw $txError
            }
            if ($movedStageToTarget -and (Test-Path -LiteralPath $BackupDir)) {
                Remove-Item -LiteralPath $BackupDir -Recurse -Force -ErrorAction SilentlyContinue
            }
        }
    }
} finally {
    if ($StageDir -and (Test-Path -LiteralPath $StageDir)) {
        Remove-Item -LiteralPath $StageDir -Recurse -Force -ErrorAction SilentlyContinue
    }
    if ($lockStream) {
        try { $lockStream.Close() } catch {}
        try { $lockStream.Dispose() } catch {}
        if ($lockFile -and (Test-Path -LiteralPath $lockFile)) {
            Remove-Item -LiteralPath $lockFile -Force -ErrorAction SilentlyContinue
        }
    }
    if ($mutexAcquired) {
        try { $mutex.ReleaseMutex() } catch {}
    }
    if ($mutex) {
        try { $mutex.Dispose() } catch {}
    }
}

Write-Host "[SYNC OK] Mirrored flow-video-director to $TargetFull"
Write-Host "Manage in Antigravity Customizations: [flow-video-director](customization://flow-video-director)"
