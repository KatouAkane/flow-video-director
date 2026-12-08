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
    private const uint MOVEFILE_REPLACE_EXISTING = 0x00000001;
    private const uint MOVEFILE_WRITE_THROUGH = 0x00000008;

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

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern bool MoveFileExW(
        string lpExistingFileName,
        string lpNewFileName,
        uint dwFlags
    );

    public static uint GetRawAttributes(string path) {
        return GetFileAttributesW(path);
    }

    public static bool IsInvalidAttributes(uint attrs) {
        return attrs == INVALID_FILE_ATTRIBUTES;
    }

    public static bool IsReparsePoint(string path) {
        uint attrs = GetFileAttributesW(path);
        return attrs != INVALID_FILE_ATTRIBUTES && (attrs & FILE_ATTRIBUTE_REPARSE_POINT) != 0;
    }

    public static void ReplaceFileAtomic(string sourcePath, string destinationPath) {
        if (!MoveFileExW(sourcePath, destinationPath, MOVEFILE_REPLACE_EXISTING | MOVEFILE_WRITE_THROUGH)) {
            int err = Marshal.GetLastWin32Error();
            throw new Win32Exception(err, "MoveFileExW failed moving '" + sourcePath + "' to '" + destinationPath + "' (Win32 error " + err + ").");
        }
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

function Get-JsonProp {
    param(
        [object]$Obj,
        [Parameter(Mandatory = $true)][string]$Name,
        [object]$Default = $null
    )
    if ($null -eq $Obj) { return $Default }
    $prop = $Obj.PSObject.Properties[$Name]
    if ($null -eq $prop) { return $Default }
    return $prop.Value
}

function ConvertTo-UniqueStringArray {
    param([object]$Items)
    $result = New-Object 'System.Collections.Generic.List[string]'
    $seen = New-Object 'System.Collections.Generic.HashSet[string]' ([System.StringComparer]::OrdinalIgnoreCase)
    if ($null -ne $Items) {
        foreach ($entry in @($Items)) {
            if ($null -eq $entry) { continue }
            $text = [string]$entry
            if ([string]::IsNullOrWhiteSpace($text)) { continue }
            if ($seen.Add($text)) {
                $result.Add($text)
            }
        }
    }
    return $result.ToArray()
}

function Test-ValidPluginManifest {
    param([Parameter(Mandatory = $true)][string]$DirPath)
    if (-not (Test-Path -LiteralPath $DirPath -PathType Container)) { return $false }
    if ([FlowPluginSyncNative]::IsReparsePoint($DirPath)) { return $false }
    $pluginJson = Join-Path $DirPath "plugin.json"
    if (-not (Test-Path -LiteralPath $pluginJson -PathType Leaf)) { return $false }
    if ([FlowPluginSyncNative]::IsReparsePoint($pluginJson)) { return $false }
    try {
        $manifest = Get-Content -LiteralPath $pluginJson -Raw -Encoding UTF8 | ConvertFrom-Json
        return ((Get-JsonProp -Obj $manifest -Name "name" -Default "") -eq "flow-video-director")
    } catch {
        return $false
    }
}

function Test-ValidRestoredMirror {
    param(
        [Parameter(Mandatory = $true)][string]$TargetPath,
        [string[]]$ExpectedEntries = @()
    )
    if (-not (Test-ValidPluginManifest -DirPath $TargetPath)) { return $false }
    foreach ($entry in @($ExpectedEntries)) {
        if (-not [string]::IsNullOrWhiteSpace($entry)) {
            if (-not (Test-Path -LiteralPath (Join-Path $TargetPath $entry))) {
                return $false
            }
        }
    }
    return $true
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

function Write-TxState {
    param(
        [Parameter(Mandatory = $true)][string]$TxFilePath,
        [Parameter(Mandatory = $true)][hashtable]$State
    )
    $parent = Split-Path -Parent $TxFilePath
    if (-not (Test-Path -LiteralPath $parent)) {
        New-Item -ItemType Directory -Path $parent -Force | Out-Null
    }
    $tmpPath = $TxFilePath + ".tmp." + [guid]::NewGuid().ToString("N")
    $json = $State | ConvertTo-Json -Depth 6
    $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
    try {
        [System.IO.File]::WriteAllText($tmpPath, $json, $utf8NoBom)
        [FlowPluginSyncNative]::ReplaceFileAtomic($tmpPath, $TxFilePath)
    } catch {
        if (Test-Path -LiteralPath $tmpPath) {
            Remove-Item -LiteralPath $tmpPath -Force -ErrorAction SilentlyContinue
        }
        throw
    }
}

function Read-TxState {
    param([Parameter(Mandatory = $true)][string]$TxFilePath)
    if (-not (Test-Path -LiteralPath $TxFilePath -PathType Leaf)) { return $null }
    if ([FlowPluginSyncNative]::IsReparsePoint($TxFilePath)) {
        throw "Refusing to read transaction journal '$TxFilePath' because it is a reparse point."
    }
    try {
        return (Get-Content -LiteralPath $TxFilePath -Raw -Encoding UTF8 | ConvertFrom-Json)
    } catch {
        throw "Corrupted sync transaction journal '$TxFilePath': $($_.Exception.Message)"
    }
}

function Remove-TxState {
    param([Parameter(Mandatory = $true)][string]$TxFilePath)
    if (Test-Path -LiteralPath $TxFilePath -PathType Leaf) {
        Remove-Item -LiteralPath $TxFilePath -Force -ErrorAction Stop
    }
}

function Test-OwnedTempSibling {
    param(
        [Parameter(Mandatory = $true)][string]$CandidatePath,
        [Parameter(Mandatory = $true)][string]$TargetParent,
        [Parameter(Mandatory = $true)][string]$SourceDir,
        [Parameter(Mandatory = $true)][string]$TargetFull,
        [Parameter(Mandatory = $true)][string]$LeafRegex
    )
    if ([string]::IsNullOrWhiteSpace($CandidatePath)) { return $false }
    try {
        $norm = Resolve-NormalizedPath $CandidatePath
    } catch {
        return $false
    }
    $parent = Split-Path -Parent $norm
    $leaf = Split-Path -Leaf $norm
    if ($parent -ine (Resolve-NormalizedPath $TargetParent)) { return $false }
    if ($leaf -notmatch $LeafRegex) { return $false }
    if ((Test-PathOverlap -PathA $norm -PathB $SourceDir) -or (Test-PathOverlap -PathA $norm -PathB $TargetFull)) { return $false }
    if ((Test-Path -LiteralPath $norm) -and [FlowPluginSyncNative]::IsReparsePoint($norm)) { return $false }
    return $true
}

function Test-OwnedStagingPath {
    param(
        [string]$CandidatePath,
        [string]$TargetParent,
        [string]$SourceDir,
        [string]$TargetFull
    )
    return Test-OwnedTempSibling `
        -CandidatePath $CandidatePath `
        -TargetParent $TargetParent `
        -SourceDir $SourceDir `
        -TargetFull $TargetFull `
        -LeafRegex '^\.flow-video-director\.stage\.[0-9a-fA-F]{32}$'
}

function Test-OwnedBackupPath {
    param(
        [string]$CandidatePath,
        [string]$TargetParent,
        [string]$SourceDir,
        [string]$TargetFull
    )
    return Test-OwnedTempSibling `
        -CandidatePath $CandidatePath `
        -TargetParent $TargetParent `
        -SourceDir $SourceDir `
        -TargetFull $TargetFull `
        -LeafRegex '^\.flow-video-director\.backup\.[A-Za-z0-9._-]+$'
}

function Clear-ConfirmedStaleStages {
    param(
        [string[]]$StaleStages,
        [Parameter(Mandatory = $true)][string]$TargetParent,
        [Parameter(Mandatory = $true)][string]$SourceDir,
        [Parameter(Mandatory = $true)][string]$TargetFull
    )
    $remaining = New-Object 'System.Collections.Generic.List[string]'
    foreach ($candidate in (ConvertTo-UniqueStringArray $StaleStages)) {
        if (-not (Test-Path -LiteralPath $candidate)) { continue }
        if (-not (Test-OwnedStagingPath -CandidatePath $candidate -TargetParent $TargetParent -SourceDir $SourceDir -TargetFull $TargetFull)) {
            [Console]::Error.WriteLine("[SYNC CLEANUP SKIPPED] Refusing to remove unverified staging path '$candidate'.")
            continue
        }
        try {
            Remove-Item -LiteralPath $candidate -Recurse -Force -ErrorAction Stop
            Write-Host "[SYNC CLEANUP] Removed stale staging directory: $candidate"
        } catch {
            [Console]::Error.WriteLine("[SYNC CLEANUP FAILED] Failed to remove stale staging directory '$candidate': $($_.Exception.Message)")
            $remaining.Add($candidate)
        }
    }
    return $remaining.ToArray()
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

function Invoke-Tier2Rollback {
    param(
        [Parameter(Mandatory = $true)][string]$TargetFull,
        [Parameter(Mandatory = $true)][string]$BackupDir,
        [string]$StageDir,
        [Parameter(Mandatory = $true)][string]$TxFile,
        [Parameter(Mandatory = $true)][string]$TargetParent,
        [Parameter(Mandatory = $true)][string]$SourceDir,
        [Parameter(Mandatory = $true)][string]$RunId,
        [string[]]$OriginalEntries = @(),
        [string[]]$BackedUpNames = @(),
        [string[]]$InstalledNames = @(),
        [string[]]$StaleStages = @(),
        [string]$OriginalErrorMessage = ""
    )

    [string[]]$origList = @(ConvertTo-UniqueStringArray $OriginalEntries)
    [string[]]$diskBackupNames = @(if (Test-Path -LiteralPath $BackupDir -PathType Container) {
        Get-ChildItem -LiteralPath $BackupDir -Force | ForEach-Object { $_.Name }
    })
    [string[]]$allBackupNames = @(ConvertTo-UniqueStringArray (@($BackedUpNames) + @($diskBackupNames)))
    [string[]]$allInstalled = @(ConvertTo-UniqueStringArray $InstalledNames)
    $backupSet = New-Object 'System.Collections.Generic.HashSet[string]' ([System.StringComparer]::OrdinalIgnoreCase)
    foreach ($bn in $allBackupNames) { [void]$backupSet.Add($bn) }
    $origSet = New-Object 'System.Collections.Generic.HashSet[string]' ([System.StringComparer]::OrdinalIgnoreCase)
    foreach ($on in $origList) { [void]$origSet.Add($on) }

    $withdrawDir = $StageDir
    if ([string]::IsNullOrWhiteSpace($withdrawDir) `
        -or (-not (Test-OwnedStagingPath -CandidatePath $withdrawDir -TargetParent $TargetParent -SourceDir $SourceDir -TargetFull $TargetFull))) {
        $withdrawDir = Join-Path $TargetParent (".flow-video-director.stage." + [guid]::NewGuid().ToString("N"))
    }
    [string[]]$staleList = @(ConvertTo-UniqueStringArray $StaleStages)

    Write-TxState -TxFilePath $TxFile -State @{
        version         = 1
        plugin          = "flow-video-director"
        runId           = $RunId
        target          = $TargetFull
        tier            = "tier2"
        phase           = "tier2_rollback"
        stageDir        = $withdrawDir
        backupDir       = $BackupDir
        originalEntries = @($origList)
        backedUp        = @($allBackupNames)
        installed       = @($allInstalled)
        staleStages     = @($staleList)
    }

    $withdrawErrors = New-Object 'System.Collections.Generic.List[string]'
    $remainingInstalled = New-Object 'System.Collections.Generic.List[string]'

    for ($i = $allInstalled.Count - 1; $i -ge 0; $i--) {
        $name = $allInstalled[$i]
        $tPath = Join-Path $TargetFull $name
        if (-not (Test-Path -LiteralPath $tPath)) { continue }
        $bPath = Join-Path $BackupDir $name
        # Skip untouched original entries that were never moved into backup
        if ((-not (Test-Path -LiteralPath $bPath)) -and $origSet.Contains($name) -and (-not $backupSet.Contains($name))) {
            continue
        }
        try {
            if (-not (Test-Path -LiteralPath $withdrawDir)) {
                New-Item -ItemType Directory -Path $withdrawDir -Force | Out-Null
            }
            $sPath = Join-Path $withdrawDir $name
            if (Test-Path -LiteralPath $sPath) {
                $sPath = Join-Path $withdrawDir (".withdrawn." + [guid]::NewGuid().ToString("N") + "." + $name)
            }
            Move-EntryWithRetry -SourcePath $tPath -DestinationPath $sPath -Attempts 3 -DelayMs 100
        } catch {
            $withdrawErrors.Add("$name ($($_.Exception.Message))")
            $remainingInstalled.Add($name)
        }
    }

    $restoreErrors = New-Object 'System.Collections.Generic.List[string]'
    $unrestored = New-Object 'System.Collections.Generic.List[string]'

    for ($i = $allBackupNames.Count - 1; $i -ge 0; $i--) {
        $name = $allBackupNames[$i]
        $bPath = Join-Path $BackupDir $name
        if (-not (Test-Path -LiteralPath $bPath)) { continue }
        $tPath = Join-Path $TargetFull $name
        try {
            if (Test-Path -LiteralPath $tPath) {
                throw "target path '$tPath' is still occupied"
            }
            Move-EntryWithRetry -SourcePath $bPath -DestinationPath $tPath -Attempts 3 -DelayMs 100
        } catch {
            $restoreErrors.Add("$name ($($_.Exception.Message))")
            $unrestored.Add($name)
        }
    }

    [string[]]$leftInBackup = @(if (Test-Path -LiteralPath $BackupDir -PathType Container) {
        Get-ChildItem -LiteralPath $BackupDir -Force | ForEach-Object { $_.Name }
    })
    [string[]]$unrestoredArr = @(ConvertTo-UniqueStringArray (@($unrestored.ToArray()) + @($leftInBackup)))
    [string[]]$remainingInstalledArr = @(ConvertTo-UniqueStringArray $remainingInstalled.ToArray())

    if (($withdrawErrors.Count -gt 0) -or ($restoreErrors.Count -gt 0) -or ($leftInBackup.Count -gt 0)) {
        Write-TxState -TxFilePath $TxFile -State @{
            version         = 1
            plugin          = "flow-video-director"
            runId           = $RunId
            target          = $TargetFull
            tier            = "tier2"
            phase           = "rollback_incomplete"
            stageDir        = $withdrawDir
            backupDir       = $BackupDir
            originalEntries = @($origList)
            backedUp        = @($leftInBackup)
            installed       = @($remainingInstalledArr)
            unrestoredItems = @($unrestoredArr)
            staleStages     = @($staleList)
        }

        $parts = New-Object 'System.Collections.Generic.List[string]'
        if (-not [string]::IsNullOrWhiteSpace($OriginalErrorMessage)) {
            $parts.Add("Transactional sync failed ($OriginalErrorMessage); rollback incomplete.")
        } else {
            $parts.Add("Interrupted transaction rollback incomplete.")
        }
        if ($withdrawErrors.Count -gt 0) {
            $parts.Add("Withdraw failures: $($withdrawErrors -join '; ').")
        }
        if ($restoreErrors.Count -gt 0) {
            $parts.Add("Restore failures: $($restoreErrors -join '; ').")
        }
        if ($unrestoredArr.Count -gt 0) {
            $parts.Add("Unrestored items: $($unrestoredArr -join ', ').")
        }
        $parts.Add("Backup preserved at: $BackupDir.")
        $parts.Add("Release locked files and re-run sync-plugin.ps1 to complete recovery.")
        [Console]::Error.WriteLine("[SYNC ROLLBACK INCOMPLETE] Unrestored items: $($unrestoredArr -join ', ') | Unwithdrawn items: $($remainingInstalledArr -join ', ') | Backup preserved at: $BackupDir")
        return [pscustomobject]@{
            Complete        = $false
            ErrorMessage    = ($parts -join " ")
            BackupPreserved = $true
            StageDir        = $withdrawDir
        }
    }

    if (-not (Test-ValidRestoredMirror -TargetPath $TargetFull -ExpectedEntries $origList)) {
        $verifyMsg = "Rollback verification failed: restored mirror at '$TargetFull' is incomplete or lacks valid flow-video-director plugin.json. Backup preserved at: $BackupDir."
        Write-TxState -TxFilePath $TxFile -State @{
            version         = 1
            plugin          = "flow-video-director"
            runId           = $RunId
            target          = $TargetFull
            tier            = "tier2"
            phase           = "rollback_incomplete"
            stageDir        = $withdrawDir
            backupDir       = $BackupDir
            originalEntries = @($origList)
            backedUp        = @($leftInBackup)
            installed       = @($remainingInstalledArr)
            unrestoredItems = @($unrestoredArr)
            staleStages     = @($staleList)
        }
        return [pscustomobject]@{
            Complete        = $false
            ErrorMessage    = $verifyMsg
            BackupPreserved = $true
            StageDir        = $withdrawDir
        }
    }

    if (Test-Path -LiteralPath $BackupDir) {
        try {
            Remove-Item -LiteralPath $BackupDir -Recurse -Force -ErrorAction Stop
        } catch {
            [Console]::Error.WriteLine("[SYNC CLEANUP FAILED] Failed to remove empty backup directory '$BackupDir': $($_.Exception.Message)")
        }
    }

    return [pscustomobject]@{
        Complete        = $true
        ErrorMessage    = ""
        BackupPreserved = $false
        StageDir        = $withdrawDir
    }
}

function Test-HasRecoverablePendingState {
    param(
        [Parameter(Mandatory = $true)][string]$TargetParent,
        [Parameter(Mandatory = $true)][string]$CanonicalTarget,
        [Parameter(Mandatory = $true)][string]$SourceDir
    )
    if (-not (Test-Path -LiteralPath $TargetParent -PathType Container)) { return $false }
    $txFile = Join-Path $TargetParent ".flow-video-director.tx.json"
    if (Test-Path -LiteralPath $txFile -PathType Leaf) {
        try {
            $tx = Read-TxState -TxFilePath $txFile
            if ((Get-JsonProp $tx "plugin" "") -eq "flow-video-director" `
                -and ((Get-JsonProp $tx "target" "") -ieq $CanonicalTarget)) {
                $phase = [string](Get-JsonProp $tx "phase" "")
                if ($phase -in @("tier1_moving_target_to_backup", "tier1_moving_stage_to_target", "tier1_verifying", "tier1_rollback_incomplete", "tier2_backing_up", "tier2_installing", "tier2_verifying", "tier2_rollback", "rollback_incomplete")) {
                    return $true
                }
            }
        } catch {
            return $false
        }
    }
    $backups = @(Get-ChildItem -LiteralPath $TargetParent -Force -Directory -Filter ".flow-video-director.backup.*" -ErrorAction SilentlyContinue)
    foreach ($bk in $backups) {
        if ((Test-OwnedBackupPath -CandidatePath $bk.FullName -TargetParent $TargetParent -SourceDir $SourceDir -TargetFull $CanonicalTarget) `
            -and (Test-ValidPluginManifest -DirPath $bk.FullName)) {
            return $true
        }
    }
    return $false
}

function Invoke-PendingSyncRecovery {
    param(
        [Parameter(Mandatory = $true)][string]$TargetParent,
        [Parameter(Mandatory = $true)][string]$TargetFull,
        [Parameter(Mandatory = $true)][string]$SourceDir,
        [Parameter(Mandatory = $true)][string]$TxFile,
        [Parameter(Mandatory = $true)][string[]]$ItemsToSync
    )

    $staleToClean = New-Object 'System.Collections.Generic.List[string]'
    $handledBackup = ""

    $tx = Read-TxState -TxFilePath $TxFile
    if ($null -ne $tx) {
        $txPlugin = [string](Get-JsonProp $tx "plugin" "")
        $txTarget = [string](Get-JsonProp $tx "target" "")
        if (($txPlugin -ne "flow-video-director") -or ($txTarget -ine $TargetFull)) {
            throw "Refusing recovery: transaction journal '$TxFile' belongs to plugin '$txPlugin' target '$txTarget' (expected '$TargetFull')."
        }
        $txRunId = [string](Get-JsonProp $tx "runId" ([guid]::NewGuid().ToString("N")))
        $txPhase = [string](Get-JsonProp $tx "phase" "")
        $txStage = [string](Get-JsonProp $tx "stageDir" "")
        $txBackup = [string](Get-JsonProp $tx "backupDir" "")
        [string[]]$txOrig = @(ConvertTo-UniqueStringArray (Get-JsonProp $tx "originalEntries" @()))
        [string[]]$txBackedUp = @(ConvertTo-UniqueStringArray (Get-JsonProp $tx "backedUp" @()))
        [string[]]$txInstalled = @(ConvertTo-UniqueStringArray (Get-JsonProp $tx "installed" @()))
        [string[]]$txStale = @(ConvertTo-UniqueStringArray (Get-JsonProp $tx "staleStages" @()))

        foreach ($s in $txStale) { $staleToClean.Add($s) }

        switch ($txPhase) {
            { $_ -in @("tier1_moving_target_to_backup", "tier1_moving_stage_to_target", "tier1_verifying", "tier1_rollback_incomplete") } {
                $backupExists = (-not [string]::IsNullOrWhiteSpace($txBackup)) `
                    -and (Test-Path -LiteralPath $txBackup -PathType Container) `
                    -and (Test-OwnedBackupPath -CandidatePath $txBackup -TargetParent $TargetParent -SourceDir $SourceDir -TargetFull $TargetFull)
                $targetExists = Test-Path -LiteralPath $TargetFull -PathType Container

                if ((-not $targetExists) -and $backupExists) {
                    if (-not (Test-ValidPluginManifest -DirPath $txBackup)) {
                        throw "Interrupted Tier-1 backup '$txBackup' lacks valid flow-video-director plugin.json; refusing recovery."
                    }
                    Write-Host "[SYNC RECOVERY] Restoring interrupted Tier-1 mirror '$txBackup' -> '$TargetFull'"
                    Move-DirectoryWithRetry -SourcePath $txBackup -DestinationPath $TargetFull -Attempts 5 -DelayMs 150
                    if (-not (Test-ValidRestoredMirror -TargetPath $TargetFull)) {
                        throw "Tier-1 recovery verification failed for '$TargetFull'."
                    }
                    $handledBackup = $txBackup
                } elseif ($targetExists -and (Test-ValidRestoredMirror -TargetPath $TargetFull -ExpectedEntries $ItemsToSync)) {
                    if ($backupExists) {
                        Write-Host "[SYNC RECOVERY] Verified completed Tier-1 mirror at '$TargetFull'; removing obsolete backup '$txBackup'"
                        Remove-Item -LiteralPath $txBackup -Recurse -Force -ErrorAction Stop
                        $handledBackup = $txBackup
                    }
                } elseif ($targetExists -and (Test-ValidPluginManifest -DirPath $TargetFull) -and (-not $backupExists)) {
                    # Interrupted before moving target to backup; target is intact
                } else {
                    throw "Unable to recover interrupted Tier-1 transaction ($txPhase): target='$TargetFull' exists=$targetExists, backup='$txBackup' exists=$backupExists."
                }
                if (-not [string]::IsNullOrWhiteSpace($txStage)) { $staleToClean.Add($txStage) }
            }
            { $_ -in @("tier2_backing_up", "tier2_installing", "tier2_verifying", "tier2_rollback", "rollback_incomplete") } {
                $backupExists = (-not [string]::IsNullOrWhiteSpace($txBackup)) `
                    -and (Test-Path -LiteralPath $txBackup -PathType Container) `
                    -and (Test-OwnedBackupPath -CandidatePath $txBackup -TargetParent $TargetParent -SourceDir $SourceDir -TargetFull $TargetFull)

                if (($txPhase -eq "tier2_verifying") -and (Test-ValidRestoredMirror -TargetPath $TargetFull -ExpectedEntries $ItemsToSync)) {
                    if ($backupExists) {
                        Write-Host "[SYNC RECOVERY] Verified completed Tier-2 mirror at '$TargetFull'; removing obsolete backup '$txBackup'"
                        Remove-Item -LiteralPath $txBackup -Recurse -Force -ErrorAction Stop
                    }
                    $handledBackup = $txBackup
                    if (-not [string]::IsNullOrWhiteSpace($txStage)) { $staleToClean.Add($txStage) }
                } else {
                    if ((-not (Test-Path -LiteralPath $TargetFull)) -and $backupExists -and (Test-ValidPluginManifest -DirPath $txBackup)) {
                        Move-DirectoryWithRetry -SourcePath $txBackup -DestinationPath $TargetFull -Attempts 5 -DelayMs 150
                        if (-not (Test-ValidRestoredMirror -TargetPath $TargetFull -ExpectedEntries $txOrig)) {
                            throw "Tier-2 recovery verification failed for '$TargetFull'."
                        }
                        $handledBackup = $txBackup
                        if (-not [string]::IsNullOrWhiteSpace($txStage)) { $staleToClean.Add($txStage) }
                    } else {
                        if (-not (Test-Path -LiteralPath $TargetFull)) {
                            New-Item -ItemType Directory -Path $TargetFull -Force | Out-Null
                        }
                        Write-Host "[SYNC RECOVERY] Recovering interrupted Tier-2 transaction ($txPhase) from '$txBackup' -> '$TargetFull'"
                        $rb = Invoke-Tier2Rollback `
                            -TargetFull $TargetFull `
                            -BackupDir $txBackup `
                            -StageDir $txStage `
                            -TxFile $TxFile `
                            -TargetParent $TargetParent `
                            -SourceDir $SourceDir `
                            -RunId $txRunId `
                            -OriginalEntries $txOrig `
                            -BackedUpNames $txBackedUp `
                            -InstalledNames $txInstalled `
                            -StaleStages $staleToClean.ToArray()
                        if (-not $rb.Complete) {
                            throw $rb.ErrorMessage
                        }
                        $handledBackup = $txBackup
                        if (-not [string]::IsNullOrWhiteSpace($txStage)) { $staleToClean.Add($txStage) }
                        if (-not [string]::IsNullOrWhiteSpace($rb.StageDir)) { $staleToClean.Add($rb.StageDir) }
                    }
                }
            }
            { $_ -in @("staging", "cleanup_pending", "tier1_committed", "tier2_committed") } {
                if ((-not [string]::IsNullOrWhiteSpace($txBackup)) `
                    -and (Test-Path -LiteralPath $txBackup -PathType Container) `
                    -and (Test-OwnedBackupPath -CandidatePath $txBackup -TargetParent $TargetParent -SourceDir $SourceDir -TargetFull $TargetFull) `
                    -and (Test-ValidPluginManifest -DirPath $TargetFull)) {
                    Remove-Item -LiteralPath $txBackup -Recurse -Force -ErrorAction Stop
                    $handledBackup = $txBackup
                }
                if (-not [string]::IsNullOrWhiteSpace($txStage)) { $staleToClean.Add($txStage) }
            }
            default {
                throw "Unknown transaction phase '$txPhase' in '$TxFile'."
            }
        }
    }

    # Fallback recovery for unjournaled interrupted backup directories on disk
    $orphanBackups = @(
        Get-ChildItem -LiteralPath $TargetParent -Force -Directory -Filter ".flow-video-director.backup.*" -ErrorAction SilentlyContinue |
        Where-Object {
            ($_.FullName -ine $handledBackup) `
            -and (Test-OwnedBackupPath -CandidatePath $_.FullName -TargetParent $TargetParent -SourceDir $SourceDir -TargetFull $TargetFull)
        }
    )
    if ($orphanBackups.Count -gt 1) {
        $names = ($orphanBackups | ForEach-Object { $_.FullName }) -join ", "
        throw "Multiple unjournaled backup directories found in '$TargetParent'; resolve manually before syncing: $names"
    }
    if ($orphanBackups.Count -eq 1) {
        $orphanBackup = $orphanBackups[0].FullName
        $backupHasManifest = Test-ValidPluginManifest -DirPath $orphanBackup
        $targetHasManifest = Test-ValidPluginManifest -DirPath $TargetFull
        if (-not $backupHasManifest -and -not $targetHasManifest) {
            throw "Found unjournaled backup '$orphanBackup' without verifiable flow-video-director plugin.json; refusing automatic recovery."
        }
        if (-not (Test-Path -LiteralPath $TargetFull)) {
            if (-not $backupHasManifest) {
                throw "Target '$TargetFull' is absent and backup '$orphanBackup' lacks valid flow-video-director plugin.json."
            }
            Write-Host "[SYNC RECOVERY] Restoring unjournaled Tier-1 backup '$orphanBackup' -> '$TargetFull'"
            Move-DirectoryWithRetry -SourcePath $orphanBackup -DestinationPath $TargetFull -Attempts 5 -DelayMs 150
            if (-not (Test-ValidRestoredMirror -TargetPath $TargetFull)) {
                throw "Unjournaled Tier-1 recovery verification failed for '$TargetFull'."
            }
        } else {
            if (-not (Test-Path -LiteralPath $TargetFull -PathType Container)) {
                throw "Target '$TargetFull' exists and is not a directory during backup recovery."
            }
            [string[]]$backupEntries = @(Get-ChildItem -LiteralPath $orphanBackup -Force | ForEach-Object { $_.Name })
            [string[]]$targetEntries = @(Get-ChildItem -LiteralPath $TargetFull -Force | ForEach-Object { $_.Name })
            [string[]]$collided = @($backupEntries | Where-Object { Test-Path -LiteralPath (Join-Path $TargetFull $_) })
            [string[]]$expectedAll = @(ConvertTo-UniqueStringArray (@($backupEntries) + @($targetEntries)))
            $orphanRunId = [guid]::NewGuid().ToString("N")
            $orphanWithdrawStage = Join-Path $TargetParent (".flow-video-director.stage." + $orphanRunId)

            Write-Host "[SYNC RECOVERY] Restoring unjournaled Tier-2 backup '$orphanBackup' -> '$TargetFull'"
            $rb = Invoke-Tier2Rollback `
                -TargetFull $TargetFull `
                -BackupDir $orphanBackup `
                -StageDir $orphanWithdrawStage `
                -TxFile $TxFile `
                -TargetParent $TargetParent `
                -SourceDir $SourceDir `
                -RunId $orphanRunId `
                -OriginalEntries $expectedAll `
                -BackedUpNames $backupEntries `
                -InstalledNames $collided `
                -StaleStages $staleToClean.ToArray()
            if (-not $rb.Complete) {
                throw $rb.ErrorMessage
            }
            if (-not [string]::IsNullOrWhiteSpace($rb.StageDir)) { $staleToClean.Add($rb.StageDir) }
        }
    }

    [string[]]$remainingStale = @(Clear-ConfirmedStaleStages `
        -StaleStages $staleToClean.ToArray() `
        -TargetParent $TargetParent `
        -SourceDir $SourceDir `
        -TargetFull $TargetFull)

    if ($remainingStale.Count -gt 0) {
        Write-TxState -TxFilePath $TxFile -State @{
            version     = 1
            plugin      = "flow-video-director"
            runId       = [guid]::NewGuid().ToString("N")
            target      = $TargetFull
            tier        = "cleanup"
            phase       = "cleanup_pending"
            stageDir    = ""
            backupDir   = ""
            staleStages = @($remainingStale)
        }
    } else {
        Remove-TxState -TxFilePath $TxFile
    }

    return $remainingStale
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

foreach ($item in $ItemsToSync) {
    $srcCheck = Join-Path $SourceDir $item
    if (-not (Test-Path -LiteralPath $srcCheck)) {
        throw "Required sync item missing in source repo: $srcCheck"
    }
}

$TargetParent = Split-Path -Parent $TargetFull
if ($DryRun) {
    if (-not (Test-HasRecoverablePendingState -TargetParent $TargetParent -CanonicalTarget $TargetFull -SourceDir $SourceDir)) {
        Assert-ValidTargetDirectory -CanonicalTarget $TargetFull -DisplayTarget $TargetFullRaw
    } else {
        Write-Host "[DRY RUN] Pending interrupted sync transaction detected; real run will recover under lock before mirroring."
    }
    Write-Host "[flow-video-director sync] Source : $SourceDir"
    Write-Host "[flow-video-director sync] Target : $TargetFull"
    Write-Host "[DRY RUN] Validated real directory identity & target safety. Would mirror: $($ItemsToSync -join ', ')"
    exit 0
}

Write-Host "[flow-video-director sync] Source : $SourceDir"
Write-Host "[flow-video-director sync] Target : $TargetFull"

# Mutual exclusion per canonical target + persistent transaction recovery + atomic swap with rollback
$mutexName = Get-TargetMutexName -CanonicalTarget $TargetFull
$mutex = New-Object System.Threading.Mutex($false, $mutexName)
$mutexAcquired = $false
$lockStream = $null
$lockFile = $null
$TxFile = $null
$StageDir = $null
$BackupDir = $null
$runId = $null
$movedOldToBackup = $false
$movedStageToTarget = $false
$txPreserved = $false
$txOwnedByCurrentRun = $false
$carriedStaleStages = @()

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
    $TxFile = Join-Path $TargetParent ".flow-video-director.tx.json"

    # Re-validate target identity & overlap under lock to prevent TOCTOU races
    $LockedTargetInfo = Get-RealAncestorChain -PathValue $TargetFull
    if ($LockedTargetInfo.TargetIsReparsePoint) {
        throw "Refusing to sync: TargetDir '$TargetFull' became a symlink or junction."
    }
    if ($LockedTargetInfo.AncestorKeys.Contains($SourceInfo.ExistingIdentity.Key) `
        -or ($LockedTargetInfo.TargetExists -and $SourceInfo.AncestorKeys.Contains($LockedTargetInfo.ExistingIdentity.Key)) `
        -or (Test-PathOverlap -PathA $SourceDir -PathB $LockedTargetInfo.CanonicalPath)) {
        throw "Refusing to sync: TargetDir '$TargetFull' overlaps SourceDir '$SourceDir' under lock."
    }

    # Step 1 under lock: identify & recover any interrupted transaction and sweep confirmed stale stages BEFORE target validation
    [string[]]$carriedStaleStages = @(Invoke-PendingSyncRecovery `
        -TargetParent $TargetParent `
        -TargetFull $TargetFull `
        -SourceDir $SourceDir `
        -TxFile $TxFile `
        -ItemsToSync $ItemsToSync)

    # Step 2 under lock: validate deployment target directory after recovery
    Assert-ValidTargetDirectory -CanonicalTarget $TargetFull -DisplayTarget $TargetFull

    $runId = [guid]::NewGuid().ToString("N")
    $StageDir = Join-Path $TargetParent (".flow-video-director.stage." + $runId)
    $BackupDir = Join-Path $TargetParent (".flow-video-director.backup." + $runId)

    Write-TxState -TxFilePath $TxFile -State @{
        version     = 1
        plugin      = "flow-video-director"
        runId       = $runId
        target      = $TargetFull
        tier        = "staging"
        phase       = "staging"
        stageDir    = $StageDir
        backupDir   = $BackupDir
        staleStages = @($carriedStaleStages)
    }
    $txOwnedByCurrentRun = $true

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
    if (-not (Test-ValidPluginManifest -DirPath $StageDir)) {
        throw "Staging verification failed: invalid plugin.json under $StageDir."
    }

    # Swap: prefer atomic whole-directory rename (Tier-1); if host holds a watch handle on $TargetFull itself,
    # fall back to persistent transactional child-entry swap (Tier-2).
    if (-not (Test-Path -LiteralPath $TargetFull)) {
        Write-TxState -TxFilePath $TxFile -State @{
            version     = 1
            plugin      = "flow-video-director"
            runId       = $runId
            target      = $TargetFull
            tier        = "tier1"
            phase       = "tier1_moving_stage_to_target"
            stageDir    = $StageDir
            backupDir   = ""
            staleStages = @($carriedStaleStages)
        }
        Move-DirectoryWithRetry -SourcePath $StageDir -DestinationPath $TargetFull -Attempts 3 -DelayMs 100
        if (-not (Test-ValidRestoredMirror -TargetPath $TargetFull -ExpectedEntries $ItemsToSync)) {
            throw "Post-swap verification failed for fresh target '$TargetFull'."
        }
        $movedStageToTarget = $true
    } else {
        $wholeDirBlocked = $false
        Write-TxState -TxFilePath $TxFile -State @{
            version     = 1
            plugin      = "flow-video-director"
            runId       = $runId
            target      = $TargetFull
            tier        = "tier1"
            phase       = "tier1_moving_target_to_backup"
            stageDir    = $StageDir
            backupDir   = $BackupDir
            staleStages = @($carriedStaleStages)
        }
        try {
            Move-DirectoryWithRetry -SourcePath $TargetFull -DestinationPath $BackupDir -Attempts 2 -DelayMs 80
            $movedOldToBackup = $true
        } catch [System.IO.IOException], [System.UnauthorizedAccessException] {
            $wholeDirBlocked = $true
        }

        if ($movedOldToBackup) {
            Write-TxState -TxFilePath $TxFile -State @{
                version     = 1
                plugin      = "flow-video-director"
                runId       = $runId
                target      = $TargetFull
                tier        = "tier1"
                phase       = "tier1_moving_stage_to_target"
                stageDir    = $StageDir
                backupDir   = $BackupDir
                staleStages = @($carriedStaleStages)
            }
            try {
                Move-DirectoryWithRetry -SourcePath $StageDir -DestinationPath $TargetFull -Attempts 3 -DelayMs 100
                Write-TxState -TxFilePath $TxFile -State @{
                    version     = 1
                    plugin      = "flow-video-director"
                    runId       = $runId
                    target      = $TargetFull
                    tier        = "tier1"
                    phase       = "tier1_verifying"
                    stageDir    = $StageDir
                    backupDir   = $BackupDir
                    staleStages = @($carriedStaleStages)
                }
                if (-not (Test-ValidRestoredMirror -TargetPath $TargetFull -ExpectedEntries $ItemsToSync)) {
                    throw "Post-swap verification failed: '$TargetFull' is missing required plugin entries."
                }
                $movedStageToTarget = $true
            } catch {
                $swapError = $_
                if ((Test-Path -LiteralPath $BackupDir) -and (-not (Test-Path -LiteralPath $TargetFull))) {
                    try {
                        Move-DirectoryWithRetry -SourcePath $BackupDir -DestinationPath $TargetFull -Attempts 5 -DelayMs 150
                        if (-not (Test-ValidRestoredMirror -TargetPath $TargetFull)) {
                            throw "Restored Tier-1 mirror failed verification."
                        }
                        $movedOldToBackup = $false
                    } catch {
                        $txPreserved = $true
                        Write-TxState -TxFilePath $TxFile -State @{
                            version     = 1
                            plugin      = "flow-video-director"
                            runId       = $runId
                            target      = $TargetFull
                            tier        = "tier1"
                            phase       = "tier1_rollback_incomplete"
                            stageDir    = $StageDir
                            backupDir   = $BackupDir
                            staleStages = @($carriedStaleStages)
                        }
                        [Console]::Error.WriteLine("[SYNC ROLLBACK INCOMPLETE] Backup preserved at: $BackupDir")
                        throw "Sync swap failed ($($swapError.Exception.Message)) and rollback from '$BackupDir' also failed ($($_.Exception.Message)). Backup preserved at: $BackupDir."
                    }
                }
                throw $swapError
            }
            if ($movedStageToTarget -and $movedOldToBackup -and (Test-Path -LiteralPath $BackupDir)) {
                try {
                    Remove-Item -LiteralPath $BackupDir -Recurse -Force -ErrorAction Stop
                } catch {
                    [Console]::Error.WriteLine("[SYNC CLEANUP FAILED] Failed to remove obsolete backup directory '$BackupDir': $($_.Exception.Message)")
                }
            }
        } elseif ($wholeDirBlocked) {
            New-Item -ItemType Directory -Path $BackupDir -Force | Out-Null
            $existingItems = @(Get-ChildItem -LiteralPath $TargetFull -Force)
            $originalEntries = @($existingItems | ForEach-Object { $_.Name })
            $backedUp = New-Object 'System.Collections.Generic.List[string]'
            $installed = New-Object 'System.Collections.Generic.List[string]'

            Write-TxState -TxFilePath $TxFile -State @{
                version         = 1
                plugin          = "flow-video-director"
                runId           = $runId
                target          = $TargetFull
                tier            = "tier2"
                phase           = "tier2_backing_up"
                stageDir        = $StageDir
                backupDir       = $BackupDir
                originalEntries = @($originalEntries)
                backedUp        = @()
                installed       = @()
                staleStages     = @($carriedStaleStages)
            }

            try {
                foreach ($existing in $existingItems) {
                    $bPath = Join-Path $BackupDir $existing.Name
                    $backedUp.Add($existing.Name)
                    Write-TxState -TxFilePath $TxFile -State @{
                        version         = 1
                        plugin          = "flow-video-director"
                        runId           = $runId
                        target          = $TargetFull
                        tier            = "tier2"
                        phase           = "tier2_backing_up"
                        stageDir        = $StageDir
                        backupDir       = $BackupDir
                        originalEntries = @($originalEntries)
                        backedUp        = @($backedUp.ToArray())
                        installed       = @()
                        staleStages     = @($carriedStaleStages)
                    }
                    Move-EntryWithRetry -SourcePath $existing.FullName -DestinationPath $bPath -Attempts 2 -DelayMs 80
                }

                Write-TxState -TxFilePath $TxFile -State @{
                    version         = 1
                    plugin          = "flow-video-director"
                    runId           = $runId
                    target          = $TargetFull
                    tier            = "tier2"
                    phase           = "tier2_installing"
                    stageDir        = $StageDir
                    backupDir       = $BackupDir
                    originalEntries = @($originalEntries)
                    backedUp        = @($backedUp.ToArray())
                    installed       = @()
                    staleStages     = @($carriedStaleStages)
                }

                foreach ($item in $ItemsToSync) {
                    $sPath = Join-Path $StageDir $item
                    $dPath = Join-Path $TargetFull $item
                    $installed.Add($item)
                    Write-TxState -TxFilePath $TxFile -State @{
                        version         = 1
                        plugin          = "flow-video-director"
                        runId           = $runId
                        target          = $TargetFull
                        tier            = "tier2"
                        phase           = "tier2_installing"
                        stageDir        = $StageDir
                        backupDir       = $BackupDir
                        originalEntries = @($originalEntries)
                        backedUp        = @($backedUp.ToArray())
                        installed       = @($installed.ToArray())
                        staleStages     = @($carriedStaleStages)
                    }
                    Move-EntryWithRetry -SourcePath $sPath -DestinationPath $dPath -Attempts 3 -DelayMs 100
                }

                Write-TxState -TxFilePath $TxFile -State @{
                    version         = 1
                    plugin          = "flow-video-director"
                    runId           = $runId
                    target          = $TargetFull
                    tier            = "tier2"
                    phase           = "tier2_verifying"
                    stageDir        = $StageDir
                    backupDir       = $BackupDir
                    originalEntries = @($originalEntries)
                    backedUp        = @($backedUp.ToArray())
                    installed       = @($installed.ToArray())
                    staleStages     = @($carriedStaleStages)
                }

                if (-not (Test-ValidRestoredMirror -TargetPath $TargetFull -ExpectedEntries $ItemsToSync)) {
                    throw "Post-swap verification failed: '$TargetFull' is missing required plugin entries."
                }
                $movedStageToTarget = $true
            } catch {
                $txError = $_
                $rb = Invoke-Tier2Rollback `
                    -TargetFull $TargetFull `
                    -BackupDir $BackupDir `
                    -StageDir $StageDir `
                    -TxFile $TxFile `
                    -TargetParent $TargetParent `
                    -SourceDir $SourceDir `
                    -RunId $runId `
                    -OriginalEntries $originalEntries `
                    -BackedUpNames $backedUp.ToArray() `
                    -InstalledNames $installed.ToArray() `
                    -StaleStages $carriedStaleStages `
                    -OriginalErrorMessage $txError.Exception.Message
                if (-not $rb.Complete) {
                    $txPreserved = $true
                    throw $rb.ErrorMessage
                }
                throw $txError
            }

            if ($movedStageToTarget -and (Test-Path -LiteralPath $BackupDir)) {
                try {
                    Remove-Item -LiteralPath $BackupDir -Recurse -Force -ErrorAction Stop
                } catch {
                    [Console]::Error.WriteLine("[SYNC CLEANUP FAILED] Failed to remove obsolete backup directory '$BackupDir': $($_.Exception.Message)")
                }
            }
        }
    }
} finally {
    $finalStale = New-Object 'System.Collections.Generic.List[string]'
    foreach ($s in @($carriedStaleStages)) {
        if (-not [string]::IsNullOrWhiteSpace($s) -and (Test-Path -LiteralPath $s)) {
            $finalStale.Add($s)
        }
    }

    if ($StageDir -and (Test-Path -LiteralPath $StageDir)) {
        try {
            Remove-Item -LiteralPath $StageDir -Recurse -Force -ErrorAction Stop
        } catch {
            $finalStale.Add($StageDir)
            [Console]::Error.WriteLine("[SYNC CLEANUP FAILED] Failed to remove staging directory '$StageDir': $($_.Exception.Message). Recorded for cleanup on next locked sync.")
        }
    }

    if ($TxFile -and $txOwnedByCurrentRun) {
        [string[]]$finalStaleArr = @(ConvertTo-UniqueStringArray $finalStale.ToArray())
        if ($txPreserved) {
            if ($finalStaleArr.Count -gt 0) {
                try {
                    $cur = Read-TxState -TxFilePath $TxFile
                    if ($null -ne $cur) {
                        [string[]]$mergedStale = @(ConvertTo-UniqueStringArray (@(Get-JsonProp $cur "staleStages" @()) + @($finalStaleArr)))
                        $stateMap = @{}
                        foreach ($prop in $cur.PSObject.Properties) {
                            $stateMap[$prop.Name] = $prop.Value
                        }
                        $stateMap["staleStages"] = @($mergedStale)
                        Write-TxState -TxFilePath $TxFile -State $stateMap
                    }
                } catch {
                    [Console]::Error.WriteLine("[SYNC CLEANUP FAILED] Unable to record stale staging path in '$TxFile': $($_.Exception.Message)")
                }
            }
        } elseif ($finalStaleArr.Count -gt 0) {
            try {
                Write-TxState -TxFilePath $TxFile -State @{
                    version     = 1
                    plugin      = "flow-video-director"
                    runId       = if ($runId) { $runId } else { [guid]::NewGuid().ToString("N") }
                    target      = $TargetFull
                    tier        = "cleanup"
                    phase       = "cleanup_pending"
                    stageDir    = ""
                    backupDir   = ""
                    staleStages = @($finalStaleArr)
                }
            } catch {
                [Console]::Error.WriteLine("[SYNC CLEANUP FAILED] Unable to persist stale staging journal '$TxFile': $($_.Exception.Message)")
            }
        } else {
            try {
                Remove-TxState -TxFilePath $TxFile
            } catch {
                [Console]::Error.WriteLine("[SYNC CLEANUP FAILED] Unable to remove transaction journal '$TxFile': $($_.Exception.Message)")
            }
        }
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
