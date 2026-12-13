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

function Test-ValidDirectChildName {
    param([object]$Name)
    if ($null -eq $Name -or (-not ($Name -is [string]))) { return $false }
    $text = [string]$Name
    if ([string]::IsNullOrWhiteSpace($text)) { return $false }
    if ($text -cne $text.Trim()) { return $false }
    if ($text -eq "." -or $text -eq "..") { return $false }
    if ($text.EndsWith(".")) { return $false }
    if ($text.Contains("\") -or $text.Contains("/") -or $text.Contains(":")) { return $false }
    if ([System.IO.Path]::IsPathRooted($text)) { return $false }
    $invalidChars = [System.IO.Path]::GetInvalidFileNameChars()
    if ($text.IndexOfAny($invalidChars) -ge 0) { return $false }
    if ([System.IO.Path]::GetFileName($text) -cne $text) { return $false }
    if ($text -match '^(?i)(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(\..*)?$') { return $false }
    return $true
}

function ConvertTo-ValidatedDirectChildNames {
    param(
        [object]$Items,
        [Parameter(Mandatory = $true)][string]$FieldName,
        [string]$BaseDir = ""
    )
    $result = New-Object 'System.Collections.Generic.List[string]'
    $seen = New-Object 'System.Collections.Generic.HashSet[string]' ([System.StringComparer]::OrdinalIgnoreCase)
    if ($null -eq $Items) { return $result.ToArray() }
    $normBase = if (-not [string]::IsNullOrWhiteSpace($BaseDir)) { Resolve-NormalizedPath $BaseDir } else { "" }
    foreach ($entry in @($Items)) {
        if (-not (Test-ValidDirectChildName -Name $entry)) {
            $desc = if ($null -eq $entry) { "<null>" } else { "'$entry'" }
            throw "Refusing sync recovery: invalid direct child entry $desc in journal field '$FieldName'."
        }
        $text = [string]$entry
        if (-not [string]::IsNullOrEmpty($normBase)) {
            $joined = Resolve-NormalizedPath (Join-Path $normBase $text)
            if (((Split-Path -Parent $joined) -ine $normBase) -or ((Split-Path -Leaf $joined) -ine $text)) {
                throw "Refusing sync recovery: entry '$text' in journal field '$FieldName' escapes base directory '$normBase'."
            }
        }
        if ($seen.Add($text)) {
            $result.Add($text)
        }
    }
    return $result.ToArray()
}

function ConvertTo-ValidatedOwnedStagePaths {
    param(
        [object]$Items,
        [Parameter(Mandatory = $true)][string]$FieldName,
        [Parameter(Mandatory = $true)][string]$TargetParent,
        [Parameter(Mandatory = $true)][string]$SourceDir,
        [Parameter(Mandatory = $true)][string]$TargetFull
    )
    $result = New-Object 'System.Collections.Generic.List[string]'
    $seen = New-Object 'System.Collections.Generic.HashSet[string]' ([System.StringComparer]::OrdinalIgnoreCase)
    if ($null -eq $Items) { return $result.ToArray() }
    foreach ($entry in @($Items)) {
        if ($null -eq $entry -or (-not ($entry -is [string])) -or [string]::IsNullOrWhiteSpace([string]$entry)) {
            $desc = if ($null -eq $entry) { "<null>" } else { "'$entry'" }
            throw "Refusing sync recovery: invalid staging path $desc in journal field '$FieldName'."
        }
        $text = [string]$entry
        if (-not (Test-OwnedStagingPath -CandidatePath $text -TargetParent $TargetParent -SourceDir $SourceDir -TargetFull $TargetFull)) {
            throw "Refusing sync recovery: staging path '$text' in journal field '$FieldName' failed ownership validation under '$TargetParent'."
        }
        if ($seen.Add($text)) {
            $result.Add($text)
        }
    }
    return $result.ToArray()
}

function ConvertTo-ValidatedOwnedBackupPaths {
    param(
        [object]$Items,
        [Parameter(Mandatory = $true)][string]$FieldName,
        [Parameter(Mandatory = $true)][string]$TargetParent,
        [Parameter(Mandatory = $true)][string]$SourceDir,
        [Parameter(Mandatory = $true)][string]$TargetFull
    )
    $result = New-Object 'System.Collections.Generic.List[string]'
    $seen = New-Object 'System.Collections.Generic.HashSet[string]' ([System.StringComparer]::OrdinalIgnoreCase)
    if ($null -eq $Items) { return $result.ToArray() }
    foreach ($entry in @($Items)) {
        if ($null -eq $entry -or (-not ($entry -is [string])) -or [string]::IsNullOrWhiteSpace([string]$entry)) {
            $desc = if ($null -eq $entry) { "<null>" } else { "'$entry'" }
            throw "Refusing sync recovery: invalid backup path $desc in journal field '$FieldName'."
        }
        $text = [string]$entry
        if (-not (Test-OwnedBackupPath -CandidatePath $text -TargetParent $TargetParent -SourceDir $SourceDir -TargetFull $TargetFull)) {
            throw "Refusing sync recovery: backup path '$text' in journal field '$FieldName' failed ownership validation under '$TargetParent'."
        }
        $norm = Resolve-NormalizedPath $text
        if ($seen.Add($norm)) {
            $result.Add($norm)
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

function Test-EmptyTargetDirectory {
    param([Parameter(Mandatory = $true)][string]$TargetPath)
    if (-not (Test-Path -LiteralPath $TargetPath -PathType Container)) { return $false }
    if ([FlowPluginSyncNative]::IsReparsePoint($TargetPath)) { return $false }
    $entries = @(Get-ChildItem -LiteralPath $TargetPath -Force)
    return ($entries.Count -eq 0)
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
    $json = $State | ConvertTo-Json -Depth 8
    $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
    try {
        [System.IO.File]::WriteAllText($tmpPath, $json, $utf8NoBom)
        for ($attempt = 1; $attempt -le 5; $attempt++) {
            try {
                [FlowPluginSyncNative]::ReplaceFileAtomic($tmpPath, $TxFilePath)
                break
            } catch {
                if ($attempt -ge 5) { throw }
                Start-Sleep -Milliseconds 30
            }
        }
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
        $normParent = Resolve-NormalizedPath $TargetParent
    } catch {
        return $false
    }
    $parent = Split-Path -Parent $norm
    $leaf = Split-Path -Leaf $norm
    if ([string]::IsNullOrWhiteSpace($parent) -or ($parent -ine $normParent)) { return $false }
    if ($leaf -notmatch $LeafRegex) { return $false }
    if ((Test-PathOverlap -PathA $norm -PathB $SourceDir) -or (Test-PathOverlap -PathA $norm -PathB $TargetFull)) { return $false }
    $rawAttrs = [FlowPluginSyncNative]::GetRawAttributes($norm)
    if (-not [FlowPluginSyncNative]::IsInvalidAttributes($rawAttrs)) {
        if ([FlowPluginSyncNative]::IsReparsePoint($norm)) { return $false }
        if (-not (Test-Path -LiteralPath $norm -PathType Container)) { return $false }
        try {
            $id = [FlowPluginSyncNative]::GetPathIdentity($norm)
            if ($id.IsReparsePoint -or (-not $id.IsDirectory)) { return $false }
            if ($id.FinalPath -ine $norm) { return $false }
        } catch {
            return $false
        }
    }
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
        -LeafRegex '^\.flow-video-director\.backup\.[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)*$'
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

function Clear-ConfirmedStaleBackups {
    param(
        [string[]]$StaleBackups,
        [Parameter(Mandatory = $true)][string]$TargetParent,
        [Parameter(Mandatory = $true)][string]$SourceDir,
        [Parameter(Mandatory = $true)][string]$TargetFull
    )
    $remaining = New-Object 'System.Collections.Generic.List[string]'
    foreach ($candidate in @(ConvertTo-UniqueStringArray $StaleBackups)) {
        if (-not (Test-Path -LiteralPath $candidate)) { continue }
        if (-not (Test-OwnedBackupPath -CandidatePath $candidate -TargetParent $TargetParent -SourceDir $SourceDir -TargetFull $TargetFull)) {
            [Console]::Error.WriteLine("[SYNC CLEANUP SKIPPED] Refusing to remove unverified backup path '$candidate'.")
            continue
        }
        $targetHasValidManifest = Test-ValidPluginManifest -DirPath $TargetFull
        if (-not $targetHasValidManifest) {
            $entries = @(Get-ChildItem -LiteralPath $candidate -Force)
            if ($entries.Count -gt 0) {
                throw "Refusing to remove non-empty stale backup '$candidate' while target '$TargetFull' lacks valid flow-video-director plugin.json."
            }
        }
        try {
            Remove-Item -LiteralPath $candidate -Recurse -Force -ErrorAction Stop
            Write-Host "[SYNC CLEANUP] Removed stale backup directory: $candidate"
        } catch {
            [Console]::Error.WriteLine("[SYNC CLEANUP FAILED] Failed to remove stale backup directory '$candidate': $($_.Exception.Message)")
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
        [string[]]$RestoredNames = @(),
        [string[]]$StaleStages = @(),
        [string[]]$StaleBackups = @(),
        [bool]$TargetWasEmpty = $false,
        [string]$OriginalErrorMessage = ""
    )

    # Pre-mutation safety gate: validate backup ownership, stage ownership, and every direct child entry BEFORE touching disk
    if ([string]::IsNullOrWhiteSpace($BackupDir) `
        -or (-not (Test-OwnedBackupPath -CandidatePath $BackupDir -TargetParent $TargetParent -SourceDir $SourceDir -TargetFull $TargetFull))) {
        throw "Refusing Tier-2 rollback: backup directory '$BackupDir' failed ownership validation under '$TargetParent'."
    }
    if (-not [string]::IsNullOrWhiteSpace($StageDir)) {
        if (-not (Test-OwnedStagingPath -CandidatePath $StageDir -TargetParent $TargetParent -SourceDir $SourceDir -TargetFull $TargetFull)) {
            throw "Refusing Tier-2 rollback: staging directory '$StageDir' failed ownership validation under '$TargetParent'."
        }
    }
    [string[]]$origList = @(ConvertTo-ValidatedDirectChildNames -Items $OriginalEntries -FieldName "originalEntries" -BaseDir $TargetFull)
    [string[]]$backedUpArg = @(ConvertTo-ValidatedDirectChildNames -Items $BackedUpNames -FieldName "backedUp" -BaseDir $TargetFull)
    [string[]]$allInstalled = @(ConvertTo-ValidatedDirectChildNames -Items $InstalledNames -FieldName "installed" -BaseDir $TargetFull)
    [string[]]$restoredInit = @(ConvertTo-ValidatedDirectChildNames -Items $RestoredNames -FieldName "restoredEntries" -BaseDir $TargetFull)
    [string[]]$staleList = @(ConvertTo-ValidatedOwnedStagePaths `
        -Items $StaleStages `
        -FieldName "staleStages" `
        -TargetParent $TargetParent `
        -SourceDir $SourceDir `
        -TargetFull $TargetFull)
    [string[]]$staleBackupList = @(ConvertTo-ValidatedOwnedBackupPaths `
        -Items $StaleBackups `
        -FieldName "staleBackups" `
        -TargetParent $TargetParent `
        -SourceDir $SourceDir `
        -TargetFull $TargetFull)

    $backupDirExists = Test-Path -LiteralPath $BackupDir -PathType Container
    [string[]]$diskBackupNames = @(if ($backupDirExists) {
        Get-ChildItem -LiteralPath $BackupDir -Force | ForEach-Object { $_.Name }
    })
    $diskBackupNames = @(ConvertTo-ValidatedDirectChildNames -Items $diskBackupNames -FieldName "backupDirEntries" -BaseDir $BackupDir)
    if ($TargetWasEmpty) {
        if (($origList.Count -gt 0) -or ($backedUpArg.Count -gt 0) -or ($restoredInit.Count -gt 0) -or ($diskBackupNames.Count -gt 0)) {
            throw "Refusing Tier-2 rollback: targetWasEmpty=true conflicts with non-empty original or backup entries."
        }
        if (Test-Path -LiteralPath $TargetFull -PathType Container) {
            $installedCheckSet = New-Object 'System.Collections.Generic.HashSet[string]' ([System.StringComparer]::OrdinalIgnoreCase)
            foreach ($instItem in $allInstalled) { [void]$installedCheckSet.Add($instItem) }
            [string[]]$targetNow = @(Get-ChildItem -LiteralPath $TargetFull -Force | ForEach-Object { $_.Name })
            [string[]]$unexpectedNow = @($targetNow | Where-Object { -not $installedCheckSet.Contains($_) })
            if ($unexpectedNow.Count -gt 0) {
                throw "Refusing Tier-2 rollback: pre-existing empty target '$TargetFull' contains unexpected entries ($($unexpectedNow -join ', ')) outside journal installed list."
            }
        }
    }
    [string[]]$allBackupNames = @(ConvertTo-UniqueStringArray (@($backedUpArg) + @($diskBackupNames)))

    $diskBackupSet = New-Object 'System.Collections.Generic.HashSet[string]' ([System.StringComparer]::OrdinalIgnoreCase)
    foreach ($bn in $diskBackupNames) { [void]$diskBackupSet.Add($bn) }
    $knownOrigSet = New-Object 'System.Collections.Generic.HashSet[string]' ([System.StringComparer]::OrdinalIgnoreCase)
    foreach ($on in $origList) { [void]$knownOrigSet.Add($on) }
    foreach ($bn in $allBackupNames) { [void]$knownOrigSet.Add($bn) }

    $restoredSet = New-Object 'System.Collections.Generic.HashSet[string]' ([System.StringComparer]::OrdinalIgnoreCase)
    $restoredList = New-Object 'System.Collections.Generic.List[string]'
    foreach ($rn in $restoredInit) {
        if ($restoredSet.Add($rn)) { $restoredList.Add($rn) }
    }
    foreach ($kn in @($knownOrigSet)) {
        if ((-not $diskBackupSet.Contains($kn)) -and (Test-Path -LiteralPath (Join-Path $TargetFull $kn))) {
            if ($restoredSet.Add($kn)) { $restoredList.Add($kn) }
        }
    }

    $pendingInstalled = New-Object 'System.Collections.Generic.List[string]'
    foreach ($inst in $allInstalled) {
        $tPath = Join-Path $TargetFull $inst
        if (-not (Test-Path -LiteralPath $tPath)) { continue }
        # Original/backed-up entries absent from backup on disk are already restored/untouched old items: never withdraw them
        if ($knownOrigSet.Contains($inst) -and (-not $diskBackupSet.Contains($inst))) {
            continue
        }
        $pendingInstalled.Add($inst)
    }

    $pendingBackup = New-Object 'System.Collections.Generic.List[string]'
    foreach ($bn in $diskBackupNames) {
        $pendingBackup.Add($bn)
    }

    $withdrawDir = $StageDir
    if ([string]::IsNullOrWhiteSpace($withdrawDir)) {
        $withdrawDir = Join-Path $TargetParent (".flow-video-director.stage." + [guid]::NewGuid().ToString("N"))
    }

    $removeIgnoreCase = {
        param($list, [string]$itemName)
        for ($idx = $list.Count - 1; $idx -ge 0; $idx--) {
            if ($list[$idx] -ieq $itemName) {
                $list.RemoveAt($idx)
            }
        }
    }

    $writeRollbackTx = {
        param([string]$PhaseName, [string[]]$UnrestoredList)
        $state = @{
            version         = 1
            plugin          = "flow-video-director"
            runId           = $RunId
            target          = $TargetFull
            tier            = "tier2"
            phase           = $PhaseName
            stageDir        = $withdrawDir
            backupDir       = $BackupDir
            targetWasEmpty  = [bool]$TargetWasEmpty
            originalEntries = @($origList)
            backedUp        = @($pendingBackup.ToArray())
            installed       = @($pendingInstalled.ToArray())
            restoredEntries = @($restoredList.ToArray())
            staleStages     = @($staleList)
            staleBackups    = @($staleBackupList)
        }
        if ($null -ne $UnrestoredList) {
            $state["unrestoredItems"] = @($UnrestoredList)
        }
        Write-TxState -TxFilePath $TxFile -State $state
    }

    & $writeRollbackTx "tier2_rollback" $null

    $withdrawErrors = New-Object 'System.Collections.Generic.List[string]'
    $failedInstalled = New-Object 'System.Collections.Generic.List[string]'
    [string[]]$toWithdraw = @($pendingInstalled.ToArray())

    for ($i = $toWithdraw.Count - 1; $i -ge 0; $i--) {
        $name = $toWithdraw[$i]
        $tPath = Join-Path $TargetFull $name
        $bPath = Join-Path $BackupDir $name
        if (-not (Test-Path -LiteralPath $tPath)) {
            & $removeIgnoreCase $pendingInstalled $name
            & $writeRollbackTx "tier2_rollback" $null
            continue
        }
        if ($knownOrigSet.Contains($name) -and (-not (Test-Path -LiteralPath $bPath))) {
            & $removeIgnoreCase $pendingInstalled $name
            if ($restoredSet.Add($name)) { $restoredList.Add($name) }
            & $writeRollbackTx "tier2_rollback" $null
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
            & $removeIgnoreCase $pendingInstalled $name
            & $writeRollbackTx "tier2_rollback" $null
        } catch {
            $withdrawErrors.Add("$name ($($_.Exception.Message))")
            $failedInstalled.Add($name)
        }
    }

    $restoreErrors = New-Object 'System.Collections.Generic.List[string]'
    $unrestored = New-Object 'System.Collections.Generic.List[string]'
    [string[]]$toRestore = @($pendingBackup.ToArray())

    for ($i = $toRestore.Count - 1; $i -ge 0; $i--) {
        $name = $toRestore[$i]
        $bPath = Join-Path $BackupDir $name
        if (-not (Test-Path -LiteralPath $bPath)) {
            & $removeIgnoreCase $pendingBackup $name
            if ((Test-Path -LiteralPath (Join-Path $TargetFull $name)) -and $restoredSet.Add($name)) {
                $restoredList.Add($name)
            }
            & $writeRollbackTx "tier2_rollback" $null
            continue
        }
        $tPath = Join-Path $TargetFull $name
        try {
            if (Test-Path -LiteralPath $tPath) {
                throw "target path '$tPath' is still occupied"
            }
            Move-EntryWithRetry -SourcePath $bPath -DestinationPath $tPath -Attempts 3 -DelayMs 100
            & $removeIgnoreCase $pendingBackup $name
            if ($restoredSet.Add($name)) { $restoredList.Add($name) }
            & $writeRollbackTx "tier2_rollback" $null
        } catch {
            $restoreErrors.Add("$name ($($_.Exception.Message))")
            $unrestored.Add($name)
        }
    }

    [string[]]$leftInBackup = @(if (Test-Path -LiteralPath $BackupDir -PathType Container) {
        Get-ChildItem -LiteralPath $BackupDir -Force | ForEach-Object { $_.Name }
    })
    [string[]]$unrestoredArr = @(ConvertTo-UniqueStringArray (@($unrestored.ToArray()) + @($leftInBackup)))
    [string[]]$remainingInstalledArr = @(ConvertTo-UniqueStringArray (@($pendingInstalled.ToArray()) + @($failedInstalled.ToArray())))

    if (($withdrawErrors.Count -gt 0) -or ($restoreErrors.Count -gt 0) -or ($leftInBackup.Count -gt 0)) {
        $pendingBackup.Clear()
        foreach ($lb in $leftInBackup) { $pendingBackup.Add($lb) }
        $pendingInstalled.Clear()
        foreach ($ri in $remainingInstalledArr) { $pendingInstalled.Add($ri) }
        & $writeRollbackTx "rollback_incomplete" $unrestoredArr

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
            Complete             = $false
            ErrorMessage         = ($parts -join " ")
            BackupPreserved      = $true
            PendingBackupCleanup = ""
            StageDir             = $withdrawDir
        }
    }

    $restoredValid = $false
    $verifyMsg = ""
    if ($TargetWasEmpty) {
        if (Test-EmptyTargetDirectory -TargetPath $TargetFull) {
            $restoredValid = $true
        } else {
            [string[]]$remainingTargetEntries = @(if (Test-Path -LiteralPath $TargetFull -PathType Container) {
                Get-ChildItem -LiteralPath $TargetFull -Force | ForEach-Object { $_.Name }
            })
            $verifyMsg = "Rollback verification failed: pre-existing empty target '$TargetFull' is not empty after rollback (remaining: $($remainingTargetEntries -join ', ')). Backup preserved at: $BackupDir."
        }
    } else {
        if (Test-ValidRestoredMirror -TargetPath $TargetFull -ExpectedEntries $origList) {
            $restoredValid = $true
        } else {
            $verifyMsg = "Rollback verification failed: restored mirror at '$TargetFull' is incomplete or lacks valid flow-video-director plugin.json. Backup preserved at: $BackupDir."
        }
    }

    if (-not $restoredValid) {
        $pendingBackup.Clear()
        foreach ($lb in $leftInBackup) { $pendingBackup.Add($lb) }
        $pendingInstalled.Clear()
        foreach ($ri in $remainingInstalledArr) { $pendingInstalled.Add($ri) }
        & $writeRollbackTx "rollback_incomplete" $unrestoredArr
        return [pscustomobject]@{
            Complete             = $false
            ErrorMessage         = $verifyMsg
            BackupPreserved      = $true
            PendingBackupCleanup = ""
            StageDir             = $withdrawDir
        }
    }

    $backupPreserved = $false
    $pendingBackupCleanup = ""
    if (Test-Path -LiteralPath $BackupDir) {
        try {
            Remove-Item -LiteralPath $BackupDir -Recurse -Force -ErrorAction Stop
        } catch {
            $backupPreserved = $true
            $pendingBackupCleanup = Resolve-NormalizedPath $BackupDir
            [Console]::Error.WriteLine("[SYNC CLEANUP FAILED] Failed to remove empty backup directory '$BackupDir': $($_.Exception.Message). Recorded for cleanup on next locked sync.")
        }
        if ((-not $backupPreserved) -and (Test-Path -LiteralPath $BackupDir)) {
            $backupPreserved = $true
            $pendingBackupCleanup = Resolve-NormalizedPath $BackupDir
        }
    }

    return [pscustomobject]@{
        Complete             = $true
        ErrorMessage         = ""
        BackupPreserved      = $backupPreserved
        PendingBackupCleanup = $pendingBackupCleanup
        StageDir             = $withdrawDir
    }
}

function Test-PathInsideDirectory {
    param([string]$Path, [string]$BaseDir)
    $prefix = [IO.Path]::GetFullPath($BaseDir).TrimEnd('\') + '\'
    return [IO.Path]::GetFullPath($Path).StartsWith($prefix, [StringComparison]::OrdinalIgnoreCase)
}

function ConvertTo-ValidatedRelativeSubpaths {
    param([object]$Items, [string]$FieldName, [string[]]$BaseDirs)
    if ($Items -isnot [array]) { throw "Refusing Tier-3: '$FieldName' must be an array." }
    $seen = [Collections.Generic.HashSet[string]]::new([StringComparer]::OrdinalIgnoreCase)
    foreach ($entry in $Items) {
        if ($entry -isnot [string]) { throw "Refusing Tier-3: invalid path in '$FieldName'." }
        $rel = $entry.Replace('/', '\')
        $parts = $rel.Split('\')
        foreach ($part in $parts) {
            if (-not (Test-ValidDirectChildName $part)) {
                throw "Refusing Tier-3: invalid relative path '$rel' in '$FieldName'."
            }
        }
        foreach ($base in $BaseDirs) {
            $path = $base
            foreach ($part in $parts) {
                $path = [IO.Path]::Combine($path, $part)
                if ([FlowPluginSyncNative]::IsReparsePoint($path)) {
                    throw "Refusing Tier-3: reparse point '$path'."
                }
            }
            if (-not (Test-PathInsideDirectory $path $base)) {
                throw "Refusing Tier-3: '$rel' escapes '$base'."
            }
        }
        if ($seen.Add($rel)) { $rel }
    }
}

# Enumerate one level at a time so no link is followed, even for unlisted entries.
function Get-Tier3Tree {
    param([string]$Root)
    $files = [Collections.Generic.List[string]]::new()
    $dirs = [Collections.Generic.List[string]]::new()
    $queue = [Collections.Generic.Queue[string]]::new()
    if ([FlowPluginSyncNative]::IsReparsePoint($Root) -or [IO.File]::Exists($Root)) {
        throw "Refusing Tier-3: invalid directory '$Root'."
    }
    if ([IO.Directory]::Exists($Root)) { $queue.Enqueue($Root) }
    while ($queue.Count) {
        foreach ($path in [IO.Directory]::GetFileSystemEntries($queue.Dequeue())) {
            $attrs = [IO.File]::GetAttributes($path)
            if ($attrs -band [IO.FileAttributes]::ReparsePoint) {
                throw "Refusing Tier-3: reparse point '$path'."
            }
            $rel = $path.Substring($Root.Length + 1)
            if ($attrs -band [IO.FileAttributes]::Directory) {
                $dirs.Add($rel)
                $queue.Enqueue($path)
            } else {
                $files.Add($rel)
            }
        }
    }
    return @{ Files = $files.ToArray(); Dirs = $dirs.ToArray() }
}

# Shared read-only preflight for dry-run, locked recovery and in-process rollback.
function Get-Tier3Snapshot {
    param([hashtable]$State, [string]$TargetFull, [string]$SourceDir, [string[]]$ItemsToSync, [switch]$Prepare)
    $stage = $State.stageDir
    $backup = $State.backupDir
    $parent = Split-Path -Parent $TargetFull
    if ($State.tier -ne "tier3" -or $State.targetWasEmpty -isnot [bool] -or
        $stage -isnot [string] -or $backup -isnot [string] -or
        -not (Test-OwnedStagingPath $stage $parent $SourceDir $TargetFull) -or
        -not (Test-OwnedBackupPath $backup $parent $SourceDir $TargetFull) -or
        $stage -ine (Resolve-NormalizedPath $stage) -or $backup -ine (Resolve-NormalizedPath $backup)) {
        throw "Refusing Tier-3: invalid journal or unowned stage/backup."
    }
    $targetTree = Get-Tier3Tree $TargetFull
    $backupTree = Get-Tier3Tree $backup
    $stageTree = Get-Tier3Tree $stage
    if ($Prepare) {
        if ($backupTree.Files.Count -or $backupTree.Dirs.Count) { throw "Tier-3 backup is not empty." }
        $State.originalFiles = $targetTree.Files
        $State.originalDirs = $targetTree.Dirs
        $State.stagedFiles = @($stageTree.Files | Where-Object { $_.Split('\')[0] -in $ItemsToSync })
        $State.stagedDirs = @($stageTree.Dirs | Where-Object { $_.Split('\')[0] -in $ItemsToSync })
    }
    $bases = @($TargetFull, $backup, $stage)
    foreach ($key in @("originalFiles", "originalDirs", "backedUpFiles", "installedFiles",
                       "restoredFiles", "unrestoredFiles", "stagedFiles", "stagedDirs")) {
        if ($key -in @("restoredFiles", "unrestoredFiles", "stagedFiles", "stagedDirs") -and
            -not $State.ContainsKey($key)) { continue }
        $State[$key] = @(ConvertTo-ValidatedRelativeSubpaths $State[$key] $key $bases)
    }
    if ($State.originalEntries -isnot [array]) { throw "Invalid Tier-3 originalEntries." }
    [void](ConvertTo-ValidatedDirectChildNames $State.originalEntries "originalEntries" $TargetFull)
    foreach ($rel in ($State.installedFiles + $State["stagedFiles"] + $State["stagedDirs"])) {
        if ($null -ne $rel -and $rel.Split('\')[0] -notin $ItemsToSync) {
            throw "Refusing Tier-3: '$rel' is outside distribution items."
        }
    }
    foreach ($rel in ($backupTree.Files + $State.backedUpFiles + $State["restoredFiles"])) {
        if ($null -ne $rel -and $rel -notin $State.originalFiles) {
            throw "Refusing Tier-3: unknown original file '$rel'."
        }
    }
    if ($State.targetWasEmpty -and ($State.originalEntries.Count -or $State.originalFiles.Count -or
        $State.originalDirs.Count -or $backupTree.Dirs.Count)) {
        throw "Refusing Tier-3: empty origin conflicts with original or backup entries."
    }
    foreach ($rel in $targetTree.Files) {
        if ($rel -notin $State.installedFiles -and $rel -notin $State.originalFiles) {
            throw "Refusing Tier-3: unexpected target file '$rel' outside transaction."
        }
    }
    return @{ Target = $targetTree; Backup = $backupTree }
}

function Test-Tier3Published {
    param([hashtable]$State, [hashtable]$Tree, [string[]]$ItemsToSync)
    if (-not (Test-ValidRestoredMirror $State.target $ItemsToSync)) { return $false }
    foreach ($rel in $State["stagedFiles"]) {
        if ($rel -notin $State.installedFiles) { return $false }
    }
    foreach ($rel in $State.installedFiles) {
        if ($rel -notin $Tree.Files) { return $false }
    }
    foreach ($rel in $Tree.Files) {
        if ($rel -notin $State.installedFiles) { return $false }
    }
    return $true
}

function Move-Tier3File {
    param([string]$From, [string]$To)
    [void][IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($To))
    for ($attempt = 1; $attempt -le 3; $attempt++) {
        try {
            [IO.File]::Move($From, $To)
            return
        } catch [IO.IOException], [UnauthorizedAccessException] {
            if ($attempt -eq 3) { throw }
            Start-Sleep -Milliseconds 80
        }
    }
}

function Remove-Tier3EmptyDirs {
    param([string]$Root, [string[]]$Dirs, [string[]]$Keep, [string[]]$IncomingFiles = @())
    foreach ($rel in ($Dirs | Sort-Object { $_.Split('\').Length } -Descending)) {
        if ($rel -in $Keep) { continue }
        $path = [IO.Path]::Combine($Root, $rel)
        if ([FlowPluginSyncNative]::IsReparsePoint($path)) { throw "Refusing reparse point '$path'." }
        if (-not [IO.Directory]::Exists($path)) { continue }
        try {
            if ([IO.Directory]::GetFileSystemEntries($path).Length -eq 0) {
                [IO.Directory]::Delete($path, $false)
                continue
            }
        } catch [IO.IOException], [UnauthorizedAccessException] {
            Write-Verbose "Keeping watched directory '$path': $_"
        }
        foreach ($file in $IncomingFiles) {
            if (Test-PathOverlap $rel $file) { throw "Directory '$path' blocks installing '$file'." }
        }
    }
}

function Invoke-Tier3LeafSync {
    param([hashtable]$State, [string]$TxFile, [string[]]$ItemsToSync)
    $target = $State.target
    $stage = $State.stageDir
    $backup = $State.backupDir
    [void][IO.Directory]::CreateDirectory($backup)
    Write-TxState $TxFile $State
    foreach ($rel in $State.originalFiles) {
        $State.backedUpFiles += $rel
        Write-TxState $TxFile $State
        Move-Tier3File ([IO.Path]::Combine($target, $rel)) ([IO.Path]::Combine($backup, $rel))
    }
    Remove-Tier3EmptyDirs $target $State.originalDirs $State.stagedDirs $State.stagedFiles

    $State.phase = "tier3_installing"
    Write-TxState $TxFile $State
    foreach ($rel in $State.stagedDirs) {
        [void][IO.Directory]::CreateDirectory([IO.Path]::Combine($target, $rel))
    }
    foreach ($rel in $State.stagedFiles) {
        $State.installedFiles += $rel
        Write-TxState $TxFile $State
        Move-Tier3File ([IO.Path]::Combine($stage, $rel)) ([IO.Path]::Combine($target, $rel))
    }

    $State.phase = "tier3_verifying"
    Write-TxState $TxFile $State
    if (-not (Test-Tier3Published $State (Get-Tier3Tree $target) $ItemsToSync)) {
        throw "Tier-3 post-install verification failed at '$target'."
    }
}

function Invoke-Tier3Rollback {
    param([hashtable]$State, [string]$TxFile, [string]$TargetFull, [string]$SourceDir, [string[]]$ItemsToSync)
    $snapshot = Get-Tier3Snapshot $State $TargetFull $SourceDir $ItemsToSync
    $backup = $State.backupDir
    $stage = $State.stageDir

    # Intent is logged before moves. Disk presence distinguishes an untouched or
    # already restored original from a same-name installation after a crash.
    $State.backedUpFiles = $snapshot.Backup.Files
    $State.restoredFiles = @($State.originalFiles | Where-Object {
        $_ -in $snapshot.Target.Files -and $_ -notin $State.backedUpFiles
    })
    $State.installedFiles = @($State.installedFiles | Where-Object {
        $_ -in $snapshot.Target.Files -and $_ -notin $State.restoredFiles
    })
    $State.phase = "tier3_rollback"
    $State.unrestoredFiles = @()
    Write-TxState $TxFile $State
    $failures = [Collections.Generic.List[string]]::new()
    foreach ($rel in $State.installedFiles) {
        $from = [IO.Path]::Combine($TargetFull, $rel)
        $to = [IO.Path]::Combine($stage, $rel)
        if ([IO.File]::Exists($to) -or [IO.Directory]::Exists($to)) {
            $to = [IO.Path]::Combine($stage, ([guid]::NewGuid().ToString("N") + ".withdraw"), $rel)
        }
        try {
            Move-Tier3File $from $to
        } catch [IO.IOException], [UnauthorizedAccessException] {
            $failures.Add("withdraw '$rel': $_")
            continue
        }
        $State.installedFiles = @($State.installedFiles -ne $rel)
        Write-TxState $TxFile $State
    }

    # Older or hand-recovered journals may only carry the original inventory.
    $createdDirs = $snapshot.Target.Dirs
    if ($State.ContainsKey("stagedDirs")) { $createdDirs = $State.stagedDirs }
    Remove-Tier3EmptyDirs $TargetFull $createdDirs $State.originalDirs
    foreach ($rel in (@("") + $State.originalDirs)) {
        try {
            [void][IO.Directory]::CreateDirectory([IO.Path]::Combine($TargetFull, $rel))
        } catch [IO.IOException], [UnauthorizedAccessException] {
            $failures.Add("recreate '$rel': $_")
        }
    }
    foreach ($rel in $State.backedUpFiles) {
        try {
            Move-Tier3File ([IO.Path]::Combine($backup, $rel)) ([IO.Path]::Combine($TargetFull, $rel))
        } catch [IO.IOException], [UnauthorizedAccessException] {
            $failures.Add("restore '$rel': $_")
            continue
        }
        $State.backedUpFiles = @($State.backedUpFiles -ne $rel)
        $State.restoredFiles += $rel
        Write-TxState $TxFile $State
    }

    $after = Get-Tier3Tree $TargetFull
    $State.backedUpFiles = (Get-Tier3Tree $backup).Files
    $missing = @($State.originalFiles | Where-Object { $_ -notin $after.Files })
    $State.unrestoredFiles = @(ConvertTo-UniqueStringArray ($State.installedFiles + $State.backedUpFiles + $missing))
    $valid = if ($State.targetWasEmpty) { $after.Files.Count -eq 0 } else { Test-ValidPluginManifest $TargetFull }
    if (-not $valid -or $failures.Count -or $State.unrestoredFiles.Count) {
        $State.phase = "tier3_rollback_incomplete"
        Write-TxState $TxFile $State
        [Console]::Error.WriteLine("[SYNC ROLLBACK INCOMPLETE] Backup preserved at: $backup")
        throw "Tier-3 rollback incomplete at '$TargetFull': $($State.unrestoredFiles -join ', ') $($failures -join ', ')"
    }
    $pending = ""
    if ([IO.Directory]::Exists($backup)) {
        try {
            Remove-Item -LiteralPath $backup -Recurse -Force -ErrorAction Stop
        } catch {
            $pending = $backup
            [Console]::Error.WriteLine("[SYNC CLEANUP FAILED] Empty backup '$backup': $_")
        }
    }
    return @{ PendingBackupCleanup = $pending }
}

function Resolve-PendingSyncRecoveryPlan {
    param(
        [Parameter(Mandatory = $true)][string]$TargetParent,
        [Parameter(Mandatory = $true)][string]$TargetFull,
        [Parameter(Mandatory = $true)][string]$SourceDir,
        [Parameter(Mandatory = $true)][string]$TxFile,
        [Parameter(Mandatory = $true)][string[]]$ItemsToSync
    )

    $plan = [ordered]@{
        HasPendingWork         = $false
        WillLeaveValidTarget   = $false
        WillLeaveValidManifest = $false
        Summary                = "none"
        JournalAction          = "none"
        HandledBackup          = ""
        TxRunId                = ""
        TxPhase                = ""
        TxStage                = ""
        TxBackup               = ""
        TxTargetWasEmpty       = $false
        LegacyPublishState     = $null
        Tier3State             = $null
        TxOrig                 = @()
        TxBackedUp             = @()
        TxInstalled            = @()
        TxRestored             = @()
        StaleStages            = @()
        StaleBackups           = @()
        OrphanAction           = "none"
        OrphanBackup           = ""
        OrphanBackupEntries    = @()
        OrphanTargetEntries    = @()
    }

    if (-not (Test-Path -LiteralPath $TargetParent -PathType Container)) {
        return [pscustomobject]$plan
    }

    $targetRawAttrs = [FlowPluginSyncNative]::GetRawAttributes($TargetFull)
    $targetExistsAny = -not [FlowPluginSyncNative]::IsInvalidAttributes($targetRawAttrs)
    $targetExistsDir = $targetExistsAny -and (Test-Path -LiteralPath $TargetFull -PathType Container)
    $allowedSyncSet = New-Object 'System.Collections.Generic.HashSet[string]' ([System.StringComparer]::OrdinalIgnoreCase)
    foreach ($it in $ItemsToSync) { [void]$allowedSyncSet.Add($it) }

    $txRawAttrs = [FlowPluginSyncNative]::GetRawAttributes($TxFile)
    if (-not [FlowPluginSyncNative]::IsInvalidAttributes($txRawAttrs)) {
        if ([FlowPluginSyncNative]::IsReparsePoint($TxFile)) {
            throw "Refusing to read transaction journal '$TxFile' because it is a reparse point."
        }
        if (-not (Test-Path -LiteralPath $TxFile -PathType Leaf)) {
            throw "Refusing recovery: transaction journal path '$TxFile' is not a regular file."
        }
        $tx = Read-TxState -TxFilePath $TxFile
        if ($null -eq $tx) {
            throw "Corrupted sync transaction journal '$TxFile': empty JSON object."
        }

        $rawPlugin = Get-JsonProp $tx "plugin" $null
        $rawTarget = Get-JsonProp $tx "target" $null
        $rawPhase = Get-JsonProp $tx "phase" $null
        $rawRunId = Get-JsonProp $tx "runId" $null
        $rawStage = Get-JsonProp $tx "stageDir" ""
        $rawBackup = Get-JsonProp $tx "backupDir" ""
        $targetWasEmptyProp = $tx.PSObject.Properties["targetWasEmpty"]
        $hasTargetWasEmptyProp = ($null -ne $targetWasEmptyProp)
        $rawTargetWasEmpty = $null
        if ($hasTargetWasEmptyProp) {
            $rawTargetWasEmpty = $targetWasEmptyProp.Value
        }
        $origPropObj = $tx.PSObject.Properties["originalEntries"]
        $hasOrigArray = (($null -ne $origPropObj) -and ($origPropObj.Value -is [System.Array]))

        foreach ($pair in @(
            @("plugin", $rawPlugin),
            @("target", $rawTarget),
            @("phase", $rawPhase),
            @("stageDir", $rawStage),
            @("backupDir", $rawBackup)
        )) {
            if ($null -ne $pair[1] -and (-not ($pair[1] -is [string]))) {
                throw "Refusing recovery: transaction journal '$TxFile' field '$($pair[0])' must be a string."
            }
        }
        if ($null -ne $rawRunId -and (-not ($rawRunId -is [string]))) {
            throw "Refusing recovery: transaction journal '$TxFile' field 'runId' must be a string."
        }
        if ($hasTargetWasEmptyProp -and ($rawTargetWasEmpty -isnot [bool])) {
            throw "Refusing recovery: transaction journal '$TxFile' field 'targetWasEmpty' must be a boolean."
        }
        $txTargetWasEmpty = [bool]$rawTargetWasEmpty

        $txPlugin = if ($null -ne $rawPlugin) { [string]$rawPlugin } else { "" }
        $txTargetRaw = if ($null -ne $rawTarget) { [string]$rawTarget } else { "" }
        $txTargetNorm = ""
        if (-not [string]::IsNullOrWhiteSpace($txTargetRaw)) {
            try {
                $txTargetNorm = Resolve-NormalizedPath $txTargetRaw
            } catch {
                throw "Refusing recovery: transaction journal '$TxFile' has invalid target path '$txTargetRaw'."
            }
        }
        if (($txPlugin -ne "flow-video-director") -or ($txTargetNorm -ine $TargetFull)) {
            throw "Refusing recovery: transaction journal '$TxFile' belongs to plugin '$txPlugin' target '$txTargetRaw' (expected '$TargetFull')."
        }

        $txRunId = if (-not [string]::IsNullOrWhiteSpace([string]$rawRunId)) { [string]$rawRunId } else { [guid]::NewGuid().ToString("N") }
        $txPhase = if ($null -ne $rawPhase) { [string]$rawPhase } else { "" }
        $txStage = if ($null -ne $rawStage) { [string]$rawStage } else { "" }
        $txBackup = if ($null -ne $rawBackup) { [string]$rawBackup } else { "" }

        if (-not [string]::IsNullOrWhiteSpace($txStage)) {
            if (-not (Test-OwnedStagingPath -CandidatePath $txStage -TargetParent $TargetParent -SourceDir $SourceDir -TargetFull $TargetFull)) {
                throw "Refusing recovery: transaction journal '$TxFile' stageDir '$txStage' failed ownership validation under '$TargetParent'."
            }
        }
        if (-not [string]::IsNullOrWhiteSpace($txBackup)) {
            if (-not (Test-OwnedBackupPath -CandidatePath $txBackup -TargetParent $TargetParent -SourceDir $SourceDir -TargetFull $TargetFull)) {
                throw "Refusing recovery: transaction journal '$TxFile' backupDir '$txBackup' failed ownership validation under '$TargetParent'."
            }
        }

        [string[]]$txOrig = @(ConvertTo-ValidatedDirectChildNames -Items (Get-JsonProp $tx "originalEntries" $null) -FieldName "originalEntries" -BaseDir $TargetFull)
        [string[]]$txBackedUp = @(ConvertTo-ValidatedDirectChildNames -Items (Get-JsonProp $tx "backedUp" $null) -FieldName "backedUp" -BaseDir $TargetFull)
        [string[]]$txInstalled = @(ConvertTo-ValidatedDirectChildNames -Items (Get-JsonProp $tx "installed" $null) -FieldName "installed" -BaseDir $TargetFull)
        [string[]]$txRestored = @(ConvertTo-ValidatedDirectChildNames -Items (Get-JsonProp $tx "restoredEntries" $null) -FieldName "restoredEntries" -BaseDir $TargetFull)
        [void](ConvertTo-ValidatedDirectChildNames -Items (Get-JsonProp $tx "unrestoredItems" $null) -FieldName "unrestoredItems" -BaseDir $TargetFull)
        [string[]]$txStale = @(ConvertTo-ValidatedOwnedStagePaths `
            -Items (Get-JsonProp $tx "staleStages" $null) `
            -FieldName "staleStages" `
            -TargetParent $TargetParent `
            -SourceDir $SourceDir `
            -TargetFull $TargetFull)
        [string[]]$txStaleBackups = @(ConvertTo-ValidatedOwnedBackupPaths `
            -Items (Get-JsonProp $tx "staleBackups" $null) `
            -FieldName "staleBackups" `
            -TargetParent $TargetParent `
            -SourceDir $SourceDir `
            -TargetFull $TargetFull)

        $plan.HasPendingWork = $true
        $plan.TxRunId = $txRunId
        $plan.TxPhase = $txPhase
        $plan.TxStage = $txStage
        $plan.TxBackup = $txBackup
        $plan.TxOrig = @($txOrig)
        $plan.TxBackedUp = @($txBackedUp)
        $plan.TxInstalled = @($txInstalled)
        $plan.TxRestored = @($txRestored)
        $plan.StaleStages = @($txStale)
        $plan.StaleBackups = @($txStaleBackups)

        # Deferred cleanup can outlive the transaction that checked these trees.
        # Recheck descendants under the current lock (and during read-only planning).
        foreach ($stalePath in ($txStale + $txStaleBackups)) {
            [void](Get-Tier3Tree $stalePath)
        }

        $backupExists = (-not [string]::IsNullOrWhiteSpace($txBackup)) -and (Test-Path -LiteralPath $txBackup -PathType Container)
        $stageExists = (-not [string]::IsNullOrWhiteSpace($txStage)) -and (Test-Path -LiteralPath $txStage -PathType Container)

        $tier2Phase = $txPhase -in @("tier2_backing_up", "tier2_installing", "tier2_verifying", "tier2_rollback", "rollback_incomplete")
        if (-not $hasTargetWasEmptyProp -and $tier2Phase -and $hasOrigArray -and
            $txOrig.Count -eq 0 -and $txBackedUp.Count -eq 0 -and $txRestored.Count -eq 0 -and
            $targetExistsDir -and ((-not $backupExists) -or (Test-EmptyTargetDirectory $txBackup))) {
            $txTargetWasEmpty = $true
        }

        if ($txTargetWasEmpty) {
            if ($tier2Phase) {
                foreach ($entry in $txInstalled) {
                    if (-not $allowedSyncSet.Contains($entry)) {
                        throw "Refusing empty-target recovery: installed entry '$entry' is outside distribution items."
                    }
                }
            }
            if ($targetExistsDir) {
                foreach ($entry in (Get-ChildItem -LiteralPath $TargetFull -Force)) {
                    if (-not $allowedSyncSet.Contains($entry.Name) -or ($tier2Phase -and $entry.Name -notin $txInstalled)) {
                        throw "Refusing empty-target recovery: unexpected entry '$($entry.Name)' in '$TargetFull'."
                    }
                }
            }
            if (($txOrig.Count -gt 0) -or ($txBackedUp.Count -gt 0) -or ($txRestored.Count -gt 0)) {
                throw "Refusing recovery: transaction journal '$TxFile' marks targetWasEmpty=true with non-empty original or backup entries."
            }
            if ($backupExists) {
                [string[]]$emptyOriginBackupCheck = @(Get-ChildItem -LiteralPath $txBackup -Force | ForEach-Object { $_.Name })
                if ($emptyOriginBackupCheck.Count -gt 0) {
                    throw "Refusing recovery: transaction journal '$TxFile' marks targetWasEmpty=true but backup '$txBackup' is non-empty."
                }
            }
        }

        switch ($txPhase) {
            { $_ -in @("tier3_backing_up", "tier3_installing", "tier3_verifying", "tier3_rollback", "tier3_rollback_incomplete") } {
                $state = @{}
                foreach ($prop in $tx.PSObject.Properties) { $state[$prop.Name] = $prop.Value }
                $state.target = $TargetFull
                $snapshot = Get-Tier3Snapshot $state $TargetFull $SourceDir $ItemsToSync
                $plan.Tier3State = $state
                $plan.HandledBackup = $txBackup
                $plan.WillLeaveValidTarget = $true
                if ($txPhase -eq "tier3_verifying" -and (Test-Tier3Published $state $snapshot.Target $ItemsToSync)) {
                    $plan.JournalAction = "tier3_finalize_completed"
                    $plan.WillLeaveValidManifest = $true
                } else {
                    if ($txPhase -in @("tier3_installing", "tier3_verifying") -and
                        $state.backedUpFiles.Count -and -not $backupExists) {
                        throw "Refusing Tier-3 recovery: expected backup '$txBackup' is missing."
                    }
                    $plan.JournalAction = "tier3_rollback"
                    $plan.WillLeaveValidManifest = -not $txTargetWasEmpty
                }
                $plan.Summary = $plan.JournalAction
            }
            { $_ -in @("tier1_moving_target_to_backup", "tier1_moving_stage_to_target", "tier1_verifying", "tier1_rollback_incomplete") } {
                if ($targetExistsAny -and (-not $targetExistsDir)) {
                    throw "Unable to recover interrupted Tier-1 transaction ($txPhase): target '$TargetFull' exists and is not a directory."
                }
                if ((-not $targetExistsAny) -and $backupExists) {
                    if ($txTargetWasEmpty) {
                        $plan.JournalAction = "tier1_restore_backup"
                        $plan.HandledBackup = $txBackup
                        $plan.TxTargetWasEmpty = $true
                        $plan.WillLeaveValidTarget = $true
                        $plan.WillLeaveValidManifest = $false
                        $plan.Summary = "tier1_restore_empty_backup"
                    } elseif (-not $hasTargetWasEmptyProp -and $txPhase -eq "tier1_moving_stage_to_target" -and
                        (Get-JsonProp $tx "tier" "") -eq "tier1" -and $rawRunId -match '^[0-9a-f]{32}$' -and
                        $txStage -ieq (Join-Path $TargetParent (".flow-video-director.stage." + $rawRunId)) -and
                        $txBackup -ieq (Join-Path $TargetParent (".flow-video-director.backup." + $rawRunId)) -and
                        (Test-EmptyTargetDirectory $txBackup) -and $stageExists -and
                        (Test-ValidRestoredMirror -TargetPath $txStage -ExpectedEntries $ItemsToSync)) {
                        foreach ($name in @("originalEntries", "backedUp", "installed", "restoredEntries")) {
                            if ($null -ne $tx.PSObject.Properties[$name]) {
                                throw "Refusing legacy Tier-1 recovery: unexpected journal field '$name'."
                            }
                        }
                        foreach ($entry in (Get-ChildItem -LiteralPath $txStage -Force)) {
                            if (-not $allowedSyncSet.Contains($entry.Name) -or
                                [FlowPluginSyncNative]::IsReparsePoint($entry.FullName) -or
                                $entry.PSIsContainer -ne (Test-Path -LiteralPath (Join-Path $SourceDir $entry.Name) -PathType Container)) {
                                throw "Refusing legacy Tier-1 recovery: unexpected staging entry '$($entry.Name)'."
                            }
                        }
                        # Persist the inferred origin before publishing so another interruption is recoverable.
                        $state = @{ targetWasEmpty = $true }
                        foreach ($prop in $tx.PSObject.Properties) { $state[$prop.Name] = $prop.Value }
                        $plan.LegacyPublishState = $state
                        $plan.JournalAction = "tier1_publish_first_install_stage"
                        $plan.HandledBackup = $txBackup
                        $plan.WillLeaveValidTarget = $true
                        $plan.WillLeaveValidManifest = $true
                        $plan.Summary = "tier1_publish_legacy_empty_target"
                    } else {
                        if (-not (Test-ValidPluginManifest -DirPath $txBackup)) {
                            throw "Interrupted Tier-1 backup '$txBackup' lacks valid flow-video-director plugin.json; refusing recovery."
                        }
                        $plan.JournalAction = "tier1_restore_backup"
                        $plan.HandledBackup = $txBackup
                        $plan.TxTargetWasEmpty = $false
                        $plan.WillLeaveValidTarget = $true
                        $plan.WillLeaveValidManifest = $true
                        $plan.Summary = "tier1_restore_backup"
                    }
                } elseif (($txPhase -in @("tier1_moving_stage_to_target", "tier1_verifying")) `
                    -and [string]::IsNullOrWhiteSpace($txBackup) `
                    -and (-not $targetExistsAny)) {
                    if ([string]::IsNullOrWhiteSpace($txStage)) {
                        throw "Unable to recover interrupted first-install transaction ($txPhase): journal '$TxFile' has empty stageDir."
                    }
                    if ($stageExists -and (Test-ValidRestoredMirror -TargetPath $txStage -ExpectedEntries $ItemsToSync)) {
                        $plan.JournalAction = "tier1_publish_first_install_stage"
                        $plan.WillLeaveValidTarget = $true
                        $plan.WillLeaveValidManifest = $true
                        $plan.Summary = "tier1_publish_first_install_stage"
                    } else {
                        $plan.JournalAction = "tier1_abort_first_install"
                        $plan.WillLeaveValidTarget = $true
                        $plan.WillLeaveValidManifest = $false
                        $plan.Summary = "tier1_abort_first_install"
                    }
                } elseif ($targetExistsDir -and (Test-ValidRestoredMirror -TargetPath $TargetFull -ExpectedEntries $ItemsToSync)) {
                    $plan.JournalAction = "tier1_finalize_completed"
                    if ($backupExists) { $plan.HandledBackup = $txBackup }
                    $plan.WillLeaveValidTarget = $true
                    $plan.WillLeaveValidManifest = $true
                    $plan.Summary = "tier1_finalize_completed"
                } elseif ($targetExistsDir -and (-not $backupExists) -and (((-not $txTargetWasEmpty) -and (Test-ValidPluginManifest -DirPath $TargetFull)) -or ($txTargetWasEmpty -and (Test-EmptyTargetDirectory -TargetPath $TargetFull)))) {
                    $plan.JournalAction = "tier1_noop_target_intact"
                    $plan.TxTargetWasEmpty = $txTargetWasEmpty
                    $plan.WillLeaveValidTarget = $true
                    $plan.WillLeaveValidManifest = (-not $txTargetWasEmpty)
                    $plan.Summary = "tier1_noop_target_intact"
                } else {
                    throw "Unable to recover interrupted Tier-1 transaction ($txPhase): target='$TargetFull' exists=$targetExistsDir, backup='$txBackup' exists=$backupExists, stage='$txStage' exists=$stageExists."
                }
            }
            { $_ -in @("tier2_backing_up", "tier2_installing", "tier2_verifying", "tier2_rollback", "rollback_incomplete") } {
                if ([string]::IsNullOrWhiteSpace($txBackup)) {
                    throw "Refusing Tier-2 recovery ($txPhase): transaction journal '$TxFile' has empty backupDir."
                }
                if ($targetExistsAny -and (-not $targetExistsDir)) {
                    throw "Refusing Tier-2 recovery ($txPhase): target '$TargetFull' exists and is not a directory."
                }
                if (($txPhase -eq "tier2_verifying") -and $targetExistsDir -and (Test-ValidRestoredMirror -TargetPath $TargetFull -ExpectedEntries $ItemsToSync)) {
                    $plan.JournalAction = "tier2_finalize_completed"
                    $plan.HandledBackup = $txBackup
                    $plan.WillLeaveValidTarget = $true
                    $plan.WillLeaveValidManifest = $true
                    $plan.Summary = "tier2_finalize_completed"
                } elseif ((-not $txTargetWasEmpty) -and (-not $targetExistsAny) -and $backupExists -and (Test-ValidPluginManifest -DirPath $txBackup)) {
                    $plan.JournalAction = "tier2_restore_whole_backup"
                    $plan.HandledBackup = $txBackup
                    $plan.WillLeaveValidTarget = $true
                    $plan.WillLeaveValidManifest = $true
                    $plan.Summary = "tier2_restore_whole_backup"
                } else {
                    if (($txPhase -in @("tier2_installing", "tier2_verifying")) -and ($txBackedUp.Count -gt 0) -and (-not $backupExists)) {
                        throw "Refusing Tier-2 recovery ($txPhase): expected backup directory '$txBackup' is missing."
                    }
                    [string[]]$diskBackupCheck = @(if ($backupExists) {
                        Get-ChildItem -LiteralPath $txBackup -Force | ForEach-Object { $_.Name }
                    })

                    if ($txTargetWasEmpty) {
                        $plan.JournalAction = "tier2_rollback"
                        $plan.HandledBackup = $txBackup
                        $plan.TxTargetWasEmpty = $true
                        $plan.WillLeaveValidTarget = $true
                        $plan.WillLeaveValidManifest = $false
                        $plan.Summary = "tier2_rollback_empty_target"
                    } else {
                        if (($txPhase -in @("tier2_rollback", "rollback_incomplete")) -and ($diskBackupCheck.Count -eq 0)) {
                            if (-not ($targetExistsDir -and (Test-ValidRestoredMirror -TargetPath $TargetFull -ExpectedEntries $txOrig))) {
                                throw "Rollback verification failed: backup '$txBackup' is empty/absent and restored mirror at '$TargetFull' is incomplete or lacks valid flow-video-director plugin.json."
                            }
                        }
                        $plan.JournalAction = "tier2_rollback"
                        $plan.HandledBackup = $txBackup
                        $plan.TxTargetWasEmpty = $false
                        $plan.WillLeaveValidTarget = $true
                        $plan.WillLeaveValidManifest = $true
                        $plan.Summary = "tier2_rollback"
                    }
                }
            }
            { $_ -in @("staging", "cleanup_pending", "tier1_committed", "tier2_committed") } {
                $plan.JournalAction = "housekeeping"
                $targetValidManifest = $targetExistsDir -and (Test-ValidPluginManifest -DirPath $TargetFull)
                if ($backupExists -and $targetValidManifest) {
                    $plan.HandledBackup = $txBackup
                }
                $plan.WillLeaveValidTarget = $false
                $plan.WillLeaveValidManifest = $targetValidManifest
                $plan.Summary = "housekeeping($txPhase)"
            }
            default {
                throw "Unknown transaction phase '$txPhase' in '$TxFile'."
            }
        }
    }

    # Check unjournaled backup siblings (any directory sharing the automatic backup prefix)
    $handledBackupSet = New-Object 'System.Collections.Generic.HashSet[string]' ([System.StringComparer]::OrdinalIgnoreCase)
    if (-not [string]::IsNullOrWhiteSpace($plan.HandledBackup)) {
        [void]$handledBackupSet.Add((Resolve-NormalizedPath $plan.HandledBackup))
    }
    foreach ($sb in @($plan.StaleBackups)) {
        if (-not [string]::IsNullOrWhiteSpace($sb)) {
            [void]$handledBackupSet.Add((Resolve-NormalizedPath $sb))
        }
    }
    $candidateBackups = @(
        Get-ChildItem -LiteralPath $TargetParent -Force -Directory -Filter ".flow-video-director.backup.*" -ErrorAction SilentlyContinue |
        Where-Object { -not $handledBackupSet.Contains((Resolve-NormalizedPath $_.FullName)) }
    )
    if ($candidateBackups.Count -gt 1) {
        $names = ($candidateBackups | ForEach-Object { $_.FullName }) -join ", "
        $msg = "Ambiguous unjournaled backup directories found in '$TargetParent' (target='$TargetFull'); preserving all directories. Resolve manually before syncing: $names"
        [Console]::Error.WriteLine("[SYNC RECOVERY AMBIGUOUS] $msg")
        throw $msg
    }
    if ($candidateBackups.Count -eq 1) {
        $orphanBackup = $candidateBackups[0].FullName
        if (-not (Test-OwnedBackupPath -CandidatePath $orphanBackup -TargetParent $TargetParent -SourceDir $SourceDir -TargetFull $TargetFull)) {
            $msg = "Ambiguous unjournaled backup directory '$orphanBackup' failed ownership verification (target='$TargetFull'); preserving both directories."
            [Console]::Error.WriteLine("[SYNC RECOVERY AMBIGUOUS] $msg")
            throw $msg
        }
        $backupHasManifest = Test-ValidPluginManifest -DirPath $orphanBackup
        if (-not $backupHasManifest) {
            $msg = "Ambiguous unjournaled backup directory '$orphanBackup' lacks verifiable flow-video-director plugin.json (target='$TargetFull'); preserving both directories without modification."
            [Console]::Error.WriteLine("[SYNC RECOVERY AMBIGUOUS] $msg")
            throw $msg
        }
        if ($plan.JournalAction -ne "none") {
            $msg = "Ambiguous unjournaled backup directory '$orphanBackup' coexists with pending journal recovery ($($plan.Summary), target='$TargetFull'); preserving both directories."
            [Console]::Error.WriteLine("[SYNC RECOVERY AMBIGUOUS] $msg")
            throw $msg
        }
        if (-not $targetExistsAny) {
            $plan.HasPendingWork = $true
            $plan.OrphanAction = "tier1_restore"
            $plan.OrphanBackup = $orphanBackup
            $plan.WillLeaveValidTarget = $true
            $plan.WillLeaveValidManifest = $true
            $plan.Summary = "unjournaled_tier1_restore"
        } else {
            if (-not $targetExistsDir) {
                $msg = "Target '$TargetFull' exists and is not a directory while unjournaled backup '$orphanBackup' is present; preserving both."
                [Console]::Error.WriteLine("[SYNC RECOVERY AMBIGUOUS] $msg")
                throw $msg
            }
            $targetPluginPath = Join-Path $TargetFull "plugin.json"
            $targetHasPluginEntry = -not [FlowPluginSyncNative]::IsInvalidAttributes([FlowPluginSyncNative]::GetRawAttributes($targetPluginPath))
            $targetHasManifest = Test-ValidPluginManifest -DirPath $TargetFull
            if ($targetHasManifest -or $targetHasPluginEntry) {
                $msg = "Ambiguous unjournaled recovery state: both target '$TargetFull' and backup directory '$orphanBackup' exist with plugin.json present in target; preserving both directories without modification."
                [Console]::Error.WriteLine("[SYNC RECOVERY AMBIGUOUS] $msg")
                throw $msg
            }
            [string[]]$backupEntries = @(Get-ChildItem -LiteralPath $orphanBackup -Force | ForEach-Object { $_.Name })
            [string[]]$targetEntries = @(Get-ChildItem -LiteralPath $TargetFull -Force | ForEach-Object { $_.Name })
            [string[]]$collided = @($backupEntries | Where-Object { Test-Path -LiteralPath (Join-Path $TargetFull $_) })
            [string[]]$unknownTargetEntries = @($targetEntries | Where-Object { -not $allowedSyncSet.Contains($_) })
            if (($collided.Count -gt 0) -or ($unknownTargetEntries.Count -gt 0)) {
                $msg = "Ambiguous unjournaled Tier-2 recovery state between target '$TargetFull' and backup directory '$orphanBackup' (collided='$($collided -join ',')', non-plugin target entries='$($unknownTargetEntries -join ',')'); preserving both directories without modification."
                [Console]::Error.WriteLine("[SYNC RECOVERY AMBIGUOUS] $msg")
                throw $msg
            }
            $plan.HasPendingWork = $true
            $plan.OrphanAction = "tier2_restore"
            $plan.OrphanBackup = $orphanBackup
            $plan.OrphanBackupEntries = @($backupEntries)
            $plan.OrphanTargetEntries = @($targetEntries)
            $plan.WillLeaveValidTarget = $true
            $plan.WillLeaveValidManifest = $true
            $plan.Summary = "unjournaled_tier2_restore"
        }
    }

    foreach ($sb in @($plan.StaleBackups)) {
        if (Test-Path -LiteralPath $sb -PathType Container) {
            if (-not $plan.WillLeaveValidManifest) {
                [string[]]$sbEntries = @(Get-ChildItem -LiteralPath $sb -Force | ForEach-Object { $_.Name })
                if ($sbEntries.Count -gt 0) {
                    throw "Refusing sync recovery: non-empty stale backup '$sb' cannot be deleted while target '$TargetFull' lacks valid flow-video-director plugin.json."
                }
            }
        }
    }

    return [pscustomobject]$plan
}

function Invoke-PendingSyncRecovery {
    param(
        [Parameter(Mandatory = $true)][string]$TargetParent,
        [Parameter(Mandatory = $true)][string]$TargetFull,
        [Parameter(Mandatory = $true)][string]$SourceDir,
        [Parameter(Mandatory = $true)][string]$TxFile,
        [Parameter(Mandatory = $true)][string[]]$ItemsToSync
    )

    # Run complete read-only validation BEFORE any disk mutation
    $plan = Resolve-PendingSyncRecoveryPlan `
        -TargetParent $TargetParent `
        -TargetFull $TargetFull `
        -SourceDir $SourceDir `
        -TxFile $TxFile `
        -ItemsToSync $ItemsToSync

    $staleToClean = New-Object 'System.Collections.Generic.List[string]'
    foreach ($s in @($plan.StaleStages)) { $staleToClean.Add($s) }
    $staleBackupsToClean = New-Object 'System.Collections.Generic.List[string]'
    foreach ($sb in @($plan.StaleBackups)) { $staleBackupsToClean.Add($sb) }
    $deferredStaleBackups = New-Object 'System.Collections.Generic.List[string]'

    switch ($plan.JournalAction) {
        "none" { }
        "tier1_restore_backup" {
            Write-Host "[SYNC RECOVERY] Restoring interrupted Tier-1 mirror '$($plan.TxBackup)' -> '$TargetFull'"
            Move-DirectoryWithRetry -SourcePath $plan.TxBackup -DestinationPath $TargetFull -Attempts 5 -DelayMs 150
            if ($plan.TxTargetWasEmpty) {
                if (-not (Test-EmptyTargetDirectory -TargetPath $TargetFull)) {
                    throw "Tier-1 empty-target recovery verification failed for '$TargetFull'."
                }
            } else {
                if (-not (Test-ValidRestoredMirror -TargetPath $TargetFull)) {
                    throw "Tier-1 recovery verification failed for '$TargetFull'."
                }
            }
            if (-not [string]::IsNullOrWhiteSpace($plan.TxStage)) { $staleToClean.Add($plan.TxStage) }
        }
        "tier1_publish_first_install_stage" {
            if ($null -ne $plan.LegacyPublishState) {
                Write-TxState -TxFilePath $TxFile -State $plan.LegacyPublishState
            }
            Write-Host "[SYNC RECOVERY] Publishing interrupted first-install stage '$($plan.TxStage)' -> '$TargetFull'"
            Move-DirectoryWithRetry -SourcePath $plan.TxStage -DestinationPath $TargetFull -Attempts 5 -DelayMs 150
            if (-not (Test-ValidRestoredMirror -TargetPath $TargetFull -ExpectedEntries $ItemsToSync)) {
                throw "First-install recovery verification failed for '$TargetFull'."
            }
            if ($plan.HandledBackup) { $staleBackupsToClean.Add($plan.HandledBackup) }
        }
        "tier1_abort_first_install" {
            Write-Host "[SYNC RECOVERY] Clearing incomplete first-install stage '$($plan.TxStage)' before fresh install"
            if (-not [string]::IsNullOrWhiteSpace($plan.TxStage)) { $staleToClean.Add($plan.TxStage) }
        }
        "tier1_finalize_completed" {
            if ((-not [string]::IsNullOrWhiteSpace($plan.TxBackup)) -and (Test-Path -LiteralPath $plan.TxBackup -PathType Container)) {
                Write-Host "[SYNC RECOVERY] Verified completed Tier-1 mirror at '$TargetFull'; removing obsolete backup '$($plan.TxBackup)'"
                $staleBackupsToClean.Add($plan.TxBackup)
            }
            if (-not [string]::IsNullOrWhiteSpace($plan.TxStage)) { $staleToClean.Add($plan.TxStage) }
        }
        "tier1_noop_target_intact" {
            if (-not [string]::IsNullOrWhiteSpace($plan.TxStage)) { $staleToClean.Add($plan.TxStage) }
        }
        "tier3_finalize_completed" {
            Write-Host "[SYNC RECOVERY] Verified completed Tier-3 mirror at '$TargetFull'"
            $staleBackupsToClean.Add($plan.TxBackup)
            $staleToClean.Add($plan.TxStage)
        }
        "tier3_rollback" {
            Write-Host "[SYNC RECOVERY] Recovering interrupted Tier-3 transaction ($($plan.TxPhase))"
            $rb = Invoke-Tier3Rollback $plan.Tier3State $TxFile $TargetFull $SourceDir $ItemsToSync
            if ($rb.PendingBackupCleanup) { $deferredStaleBackups.Add($rb.PendingBackupCleanup) }
            $staleToClean.Add($plan.TxStage)
        }
        "tier2_finalize_completed" {
            if ((-not [string]::IsNullOrWhiteSpace($plan.TxBackup)) -and (Test-Path -LiteralPath $plan.TxBackup -PathType Container)) {
                Write-Host "[SYNC RECOVERY] Verified completed Tier-2 mirror at '$TargetFull'; removing obsolete backup '$($plan.TxBackup)'"
                $staleBackupsToClean.Add($plan.TxBackup)
            }
            if (-not [string]::IsNullOrWhiteSpace($plan.TxStage)) { $staleToClean.Add($plan.TxStage) }
        }
        "tier2_restore_whole_backup" {
            Write-Host "[SYNC RECOVERY] Restoring interrupted Tier-2 backup '$($plan.TxBackup)' -> '$TargetFull'"
            Move-DirectoryWithRetry -SourcePath $plan.TxBackup -DestinationPath $TargetFull -Attempts 5 -DelayMs 150
            if (-not (Test-ValidRestoredMirror -TargetPath $TargetFull -ExpectedEntries $plan.TxOrig)) {
                throw "Tier-2 recovery verification failed for '$TargetFull'."
            }
            if (-not [string]::IsNullOrWhiteSpace($plan.TxStage)) { $staleToClean.Add($plan.TxStage) }
        }
        "tier2_rollback" {
            if (-not (Test-Path -LiteralPath $TargetFull)) {
                New-Item -ItemType Directory -Path $TargetFull -Force | Out-Null
            }
            Write-Host "[SYNC RECOVERY] Recovering interrupted Tier-2 transaction ($($plan.TxPhase)) from '$($plan.TxBackup)' -> '$TargetFull'"
            $rb = Invoke-Tier2Rollback `
                -TargetFull $TargetFull `
                -BackupDir $plan.TxBackup `
                -StageDir $plan.TxStage `
                -TxFile $TxFile `
                -TargetParent $TargetParent `
                -SourceDir $SourceDir `
                -RunId $plan.TxRunId `
                -OriginalEntries $plan.TxOrig `
                -BackedUpNames $plan.TxBackedUp `
                -InstalledNames $plan.TxInstalled `
                -RestoredNames $plan.TxRestored `
                -StaleStages $staleToClean.ToArray() `
                -StaleBackups $staleBackupsToClean.ToArray() `
                -TargetWasEmpty $plan.TxTargetWasEmpty
            if (-not $rb.Complete) {
                throw $rb.ErrorMessage
            }
            if ($rb.BackupPreserved -and (-not [string]::IsNullOrWhiteSpace($rb.PendingBackupCleanup))) {
                $deferredStaleBackups.Add($rb.PendingBackupCleanup)
            }
            if (-not [string]::IsNullOrWhiteSpace($plan.TxStage)) { $staleToClean.Add($plan.TxStage) }
            if (-not [string]::IsNullOrWhiteSpace($rb.StageDir)) { $staleToClean.Add($rb.StageDir) }
        }
        "housekeeping" {
            if ((-not [string]::IsNullOrWhiteSpace($plan.HandledBackup)) -and (Test-Path -LiteralPath $plan.HandledBackup -PathType Container)) {
                $staleBackupsToClean.Add($plan.HandledBackup)
            }
            if (-not [string]::IsNullOrWhiteSpace($plan.TxStage)) { $staleToClean.Add($plan.TxStage) }
        }
        default {
            throw "Unexpected recovery action '$($plan.JournalAction)'."
        }
    }

    switch ($plan.OrphanAction) {
        "none" { }
        "tier1_restore" {
            Write-Host "[SYNC RECOVERY] Restoring unjournaled Tier-1 backup '$($plan.OrphanBackup)' -> '$TargetFull'"
            Move-DirectoryWithRetry -SourcePath $plan.OrphanBackup -DestinationPath $TargetFull -Attempts 5 -DelayMs 150
            if (-not (Test-ValidRestoredMirror -TargetPath $TargetFull)) {
                throw "Unjournaled Tier-1 recovery verification failed for '$TargetFull'."
            }
        }
        "tier2_restore" {
            [string[]]$expectedAll = @(ConvertTo-UniqueStringArray (@($plan.OrphanBackupEntries) + @($plan.OrphanTargetEntries)))
            $orphanRunId = [guid]::NewGuid().ToString("N")
            $orphanWithdrawStage = Join-Path $TargetParent (".flow-video-director.stage." + $orphanRunId)

            Write-Host "[SYNC RECOVERY] Restoring unjournaled Tier-2 backup '$($plan.OrphanBackup)' -> '$TargetFull'"
            $rb = Invoke-Tier2Rollback `
                -TargetFull $TargetFull `
                -BackupDir $plan.OrphanBackup `
                -StageDir $orphanWithdrawStage `
                -TxFile $TxFile `
                -TargetParent $TargetParent `
                -SourceDir $SourceDir `
                -RunId $orphanRunId `
                -OriginalEntries $expectedAll `
                -BackedUpNames $plan.OrphanBackupEntries `
                -InstalledNames @() `
                -StaleStages $staleToClean.ToArray() `
                -StaleBackups $staleBackupsToClean.ToArray() `
                -TargetWasEmpty $false
            if (-not $rb.Complete) {
                throw $rb.ErrorMessage
            }
            if ($rb.BackupPreserved -and (-not [string]::IsNullOrWhiteSpace($rb.PendingBackupCleanup))) {
                $deferredStaleBackups.Add($rb.PendingBackupCleanup)
            }
            if (-not [string]::IsNullOrWhiteSpace($rb.StageDir)) { $staleToClean.Add($rb.StageDir) }
        }
        default {
            throw "Unexpected orphan recovery action '$($plan.OrphanAction)'."
        }
    }

    [string[]]$remainingStale = @(Clear-ConfirmedStaleStages `
        -StaleStages $staleToClean.ToArray() `
        -TargetParent $TargetParent `
        -SourceDir $SourceDir `
        -TargetFull $TargetFull)

    $deferredBackupSet = New-Object 'System.Collections.Generic.HashSet[string]' ([System.StringComparer]::OrdinalIgnoreCase)
    foreach ($db in @($deferredStaleBackups.ToArray())) {
        if (-not [string]::IsNullOrWhiteSpace($db)) {
            [void]$deferredBackupSet.Add((Resolve-NormalizedPath $db))
        }
    }
    [string[]]$backupsToTryNow = @($staleBackupsToClean.ToArray() | Where-Object {
        (-not [string]::IsNullOrWhiteSpace($_)) -and (-not $deferredBackupSet.Contains((Resolve-NormalizedPath $_)))
    })
    [string[]]$clearedRemainingBackups = @(Clear-ConfirmedStaleBackups `
        -StaleBackups $backupsToTryNow `
        -TargetParent $TargetParent `
        -SourceDir $SourceDir `
        -TargetFull $TargetFull)
    [string[]]$remainingStaleBackups = @(ConvertTo-UniqueStringArray (@($clearedRemainingBackups) + @($deferredStaleBackups.ToArray())))

    if (($remainingStale.Count -gt 0) -or ($remainingStaleBackups.Count -gt 0)) {
        Write-TxState -TxFilePath $TxFile -State @{
            version      = 1
            plugin       = "flow-video-director"
            runId        = [guid]::NewGuid().ToString("N")
            target       = $TargetFull
            tier         = "cleanup"
            phase        = "cleanup_pending"
            stageDir     = ""
            backupDir    = ""
            staleStages  = @($remainingStale)
            staleBackups = @($remainingStaleBackups)
        }
    } else {
        Remove-TxState -TxFilePath $TxFile
    }

    return [pscustomobject]@{
        StaleStages  = @($remainingStale)
        StaleBackups = @($remainingStaleBackups)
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

foreach ($item in $ItemsToSync) {
    $srcCheck = Join-Path $SourceDir $item
    if (-not (Test-Path -LiteralPath $srcCheck)) {
        throw "Required sync item missing in source repo: $srcCheck"
    }
}

$TargetParent = Split-Path -Parent $TargetFull
if ($DryRun) {
    $dryTxFile = Join-Path $TargetParent ".flow-video-director.tx.json"
    $dryPlan = Resolve-PendingSyncRecoveryPlan `
        -TargetParent $TargetParent `
        -TargetFull $TargetFull `
        -SourceDir $SourceDir `
        -TxFile $dryTxFile `
        -ItemsToSync $ItemsToSync
    if (-not $dryPlan.WillLeaveValidTarget) {
        Assert-ValidTargetDirectory -CanonicalTarget $TargetFull -DisplayTarget $TargetFullRaw
    } elseif ($dryPlan.Tier3State) {
        Write-Host "[DRY RUN] Pending recovery detected: $($dryPlan.Summary) ($($dryPlan.TxPhase))"
    } else {
        Write-Host "[DRY RUN] Pending interrupted sync transaction detected ($($dryPlan.Summary)); real run will recover under lock before mirroring."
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
$useTier3 = $false
$carriedStaleStages = @()
$carriedStaleBackups = @()
$pendingStaleBackups = New-Object 'System.Collections.Generic.List[string]'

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

    # Step 1 under lock: identify & recover any interrupted transaction and sweep confirmed stale stages/backups BEFORE target validation
    $recoveryResult = Invoke-PendingSyncRecovery `
        -TargetParent $TargetParent `
        -TargetFull $TargetFull `
        -SourceDir $SourceDir `
        -TxFile $TxFile `
        -ItemsToSync $ItemsToSync
    [string[]]$carriedStaleStages = @($recoveryResult.StaleStages)
    [string[]]$carriedStaleBackups = @($recoveryResult.StaleBackups)

    # Step 2 under lock: validate deployment target directory after recovery
    Assert-ValidTargetDirectory -CanonicalTarget $TargetFull -DisplayTarget $TargetFull

    $runId = [guid]::NewGuid().ToString("N")
    $StageDir = Join-Path $TargetParent (".flow-video-director.stage." + $runId)
    $BackupDir = Join-Path $TargetParent (".flow-video-director.backup." + $runId)

    Write-TxState -TxFilePath $TxFile -State @{
        version      = 1
        plugin       = "flow-video-director"
        runId        = $runId
        target       = $TargetFull
        tier         = "staging"
        phase        = "staging"
        stageDir     = $StageDir
        backupDir    = $BackupDir
        staleStages  = @($carriedStaleStages)
        staleBackups = @($carriedStaleBackups)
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
            version      = 1
            plugin       = "flow-video-director"
            runId        = $runId
            target       = $TargetFull
            tier         = "tier1"
            phase        = "tier1_moving_stage_to_target"
            stageDir     = $StageDir
            backupDir    = ""
            staleStages  = @($carriedStaleStages)
            staleBackups = @($carriedStaleBackups)
        }
        Move-DirectoryWithRetry -SourcePath $StageDir -DestinationPath $TargetFull -Attempts 3 -DelayMs 100
        if (-not (Test-ValidRestoredMirror -TargetPath $TargetFull -ExpectedEntries $ItemsToSync)) {
            throw "Post-swap verification failed for fresh target '$TargetFull'."
        }
        $movedStageToTarget = $true
    } else {
        $wholeDirBlocked = $false
        $targetWasEmpty = Test-EmptyTargetDirectory -TargetPath $TargetFull
        Write-TxState -TxFilePath $TxFile -State @{
            version        = 1
            plugin         = "flow-video-director"
            runId          = $runId
            target         = $TargetFull
            tier           = "tier1"
            phase          = "tier1_moving_target_to_backup"
            stageDir       = $StageDir
            backupDir      = $BackupDir
            targetWasEmpty = [bool]$targetWasEmpty
            staleStages    = @($carriedStaleStages)
            staleBackups   = @($carriedStaleBackups)
        }
        try {
            Move-DirectoryWithRetry -SourcePath $TargetFull -DestinationPath $BackupDir -Attempts 2 -DelayMs 80
            $movedOldToBackup = $true
        } catch [System.IO.IOException], [System.UnauthorizedAccessException] {
            $wholeDirBlocked = $true
        }

        if ($movedOldToBackup) {
            Write-TxState -TxFilePath $TxFile -State @{
                version        = 1
                plugin         = "flow-video-director"
                runId          = $runId
                target         = $TargetFull
                tier           = "tier1"
                phase          = "tier1_moving_stage_to_target"
                stageDir       = $StageDir
                backupDir      = $BackupDir
                targetWasEmpty = [bool]$targetWasEmpty
                staleStages    = @($carriedStaleStages)
                staleBackups   = @($carriedStaleBackups)
            }
            try {
                Move-DirectoryWithRetry -SourcePath $StageDir -DestinationPath $TargetFull -Attempts 3 -DelayMs 100
                Write-TxState -TxFilePath $TxFile -State @{
                    version        = 1
                    plugin         = "flow-video-director"
                    runId          = $runId
                    target         = $TargetFull
                    tier           = "tier1"
                    phase          = "tier1_verifying"
                    stageDir       = $StageDir
                    backupDir      = $BackupDir
                    targetWasEmpty = [bool]$targetWasEmpty
                    staleStages    = @($carriedStaleStages)
                    staleBackups   = @($carriedStaleBackups)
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
                        $t1RestoredOk = if ($targetWasEmpty) {
                            Test-EmptyTargetDirectory -TargetPath $TargetFull
                        } else {
                            Test-ValidRestoredMirror -TargetPath $TargetFull
                        }
                        if (-not $t1RestoredOk) {
                            throw "Restored Tier-1 mirror failed verification."
                        }
                        $movedOldToBackup = $false
                    } catch {
                        $txPreserved = $true
                        Write-TxState -TxFilePath $TxFile -State @{
                            version        = 1
                            plugin         = "flow-video-director"
                            runId          = $runId
                            target         = $TargetFull
                            tier           = "tier1"
                            phase          = "tier1_rollback_incomplete"
                            stageDir       = $StageDir
                            backupDir      = $BackupDir
                            targetWasEmpty = [bool]$targetWasEmpty
                            staleStages    = @($carriedStaleStages)
                            staleBackups   = @($carriedStaleBackups)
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
                    $pendingStaleBackups.Add((Resolve-NormalizedPath $BackupDir))
                    [Console]::Error.WriteLine("[SYNC CLEANUP FAILED] Failed to remove obsolete backup directory '$BackupDir': $($_.Exception.Message). Recorded for cleanup on next locked sync.")
                }
                if (Test-Path -LiteralPath $BackupDir) {
                    $pendingStaleBackups.Add((Resolve-NormalizedPath $BackupDir))
                }
            }
        } elseif ($wholeDirBlocked) {
            $existingItems = @(Get-ChildItem -LiteralPath $TargetFull -Force)
            $originalEntries = @($existingItems | ForEach-Object { $_.Name })
            $targetWasEmpty = ($originalEntries.Count -eq 0)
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
                targetWasEmpty  = [bool]$targetWasEmpty
                originalEntries = @($originalEntries)
                backedUp        = @()
                installed       = @()
                staleStages     = @($carriedStaleStages)
                staleBackups    = @($carriedStaleBackups)
            }

            try {
                New-Item -ItemType Directory -Path $BackupDir -Force | Out-Null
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
                        targetWasEmpty  = [bool]$targetWasEmpty
                        originalEntries = @($originalEntries)
                        backedUp        = @($backedUp.ToArray())
                        installed       = @()
                        staleStages     = @($carriedStaleStages)
                        staleBackups    = @($carriedStaleBackups)
                    }
                    try {
                        Move-EntryWithRetry -SourcePath $existing.FullName -DestinationPath $bPath -Attempts 2 -DelayMs 80
                    } catch [System.IO.IOException], [System.UnauthorizedAccessException] {
                        $useTier3 = $existing.PSIsContainer -and (-not [FlowPluginSyncNative]::IsReparsePoint($existing.FullName))
                        throw
                    }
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
                    targetWasEmpty  = [bool]$targetWasEmpty
                    originalEntries = @($originalEntries)
                    backedUp        = @($backedUp.ToArray())
                    installed       = @()
                    staleStages     = @($carriedStaleStages)
                    staleBackups    = @($carriedStaleBackups)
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
                        targetWasEmpty  = [bool]$targetWasEmpty
                        originalEntries = @($originalEntries)
                        backedUp        = @($backedUp.ToArray())
                        installed       = @($installed.ToArray())
                        staleStages     = @($carriedStaleStages)
                        staleBackups    = @($carriedStaleBackups)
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
                    targetWasEmpty  = [bool]$targetWasEmpty
                    originalEntries = @($originalEntries)
                    backedUp        = @($backedUp.ToArray())
                    installed       = @($installed.ToArray())
                    staleStages     = @($carriedStaleStages)
                    staleBackups    = @($carriedStaleBackups)
                }

                if (-not (Test-ValidRestoredMirror -TargetPath $TargetFull -ExpectedEntries $ItemsToSync)) {
                    throw "Post-swap verification failed: '$TargetFull' is missing required plugin entries."
                }
                $movedStageToTarget = $true
            } catch {
                $txError = $_
                $rollbackStage = $StageDir
                $rollbackStale = @($carriedStaleStages)
                if ($useTier3) {
                    # No installs yet. Keep the prepared stage out of withdrawal,
                    # but track it for cleanup if pre-rollback itself is interrupted.
                    $rollbackStage = ""
                    $rollbackStale += $StageDir
                }
                $txPreserved = $true
                $rb = Invoke-Tier2Rollback `
                    -TargetFull $TargetFull `
                    -BackupDir $BackupDir `
                    -StageDir $rollbackStage `
                    -TxFile $TxFile `
                    -TargetParent $TargetParent `
                    -SourceDir $SourceDir `
                    -RunId $runId `
                    -OriginalEntries $originalEntries `
                    -BackedUpNames $backedUp.ToArray() `
                    -InstalledNames $installed.ToArray() `
                    -StaleStages $rollbackStale `
                    -StaleBackups $carriedStaleBackups `
                    -TargetWasEmpty $targetWasEmpty `
                    -OriginalErrorMessage $txError.Exception.Message
                if (-not $rb.Complete) {
                    $txPreserved = $true
                    throw $rb.ErrorMessage
                }
                if ($rb.BackupPreserved -and (-not [string]::IsNullOrWhiteSpace($rb.PendingBackupCleanup))) {
                    $pendingStaleBackups.Add($rb.PendingBackupCleanup)
                }
                $txPreserved = $false
                if (-not $useTier3) { throw $txError }

                Write-Host "[SYNC] Tier-3 leaf sync for watched subdirectories"
                $leafState = @{
                    version = 1
                    plugin = "flow-video-director"
                    runId = $runId
                    target = $TargetFull
                    tier = "tier3"
                    phase = "tier3_backing_up"
                    stageDir = $StageDir
                    backupDir = $BackupDir
                    targetWasEmpty = [bool]$targetWasEmpty
                    originalEntries = @($originalEntries)
                    backedUpFiles = @()
                    installedFiles = @()
                    staleStages = @($carriedStaleStages)
                    staleBackups = @($carriedStaleBackups)
                }
                [void](Get-Tier3Snapshot $leafState $TargetFull $SourceDir $ItemsToSync -Prepare)
                $txPreserved = $true
                try {
                    Invoke-Tier3LeafSync $leafState $TxFile $ItemsToSync
                    $movedStageToTarget = $true
                    $txPreserved = $false
                } catch {
                    $leafError = $_
                    $rb = Invoke-Tier3Rollback $leafState $TxFile $TargetFull $SourceDir $ItemsToSync
                    if ($rb.PendingBackupCleanup) { $pendingStaleBackups.Add($rb.PendingBackupCleanup) }
                    $txPreserved = $false
                    throw $leafError
                }
            }

            if ($movedStageToTarget -and (Test-Path -LiteralPath $BackupDir)) {
                try {
                    Remove-Item -LiteralPath $BackupDir -Recurse -Force -ErrorAction Stop
                } catch {
                    $pendingStaleBackups.Add((Resolve-NormalizedPath $BackupDir))
                    [Console]::Error.WriteLine("[SYNC CLEANUP FAILED] Failed to remove obsolete backup directory '$BackupDir': $($_.Exception.Message). Recorded for cleanup on next locked sync.")
                }
                if (Test-Path -LiteralPath $BackupDir) {
                    $pendingStaleBackups.Add((Resolve-NormalizedPath $BackupDir))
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
            if ($useTier3) { [void](Get-Tier3Tree $StageDir) }
            Remove-Item -LiteralPath $StageDir -Recurse -Force -ErrorAction Stop
        } catch {
            $finalStale.Add($StageDir)
            [Console]::Error.WriteLine("[SYNC CLEANUP FAILED] Failed to remove staging directory '$StageDir': $($_.Exception.Message). Recorded for cleanup on next locked sync.")
        }
    }

    $finalStaleBackups = New-Object 'System.Collections.Generic.List[string]'
    foreach ($b in (@($carriedStaleBackups) + @($pendingStaleBackups.ToArray()))) {
        if (-not [string]::IsNullOrWhiteSpace($b) -and (Test-Path -LiteralPath $b)) {
            $finalStaleBackups.Add((Resolve-NormalizedPath $b))
        }
    }

    if ($TxFile -and $txOwnedByCurrentRun) {
        [string[]]$finalStaleArr = @(ConvertTo-UniqueStringArray $finalStale.ToArray())
        [string[]]$finalStaleBackupsArr = @(ConvertTo-UniqueStringArray $finalStaleBackups.ToArray())
        if ($txPreserved) {
            if (($finalStaleArr.Count -gt 0) -or ($finalStaleBackupsArr.Count -gt 0)) {
                try {
                    $cur = Read-TxState -TxFilePath $TxFile
                    if ($null -ne $cur) {
                        [string[]]$mergedStale = @(ConvertTo-UniqueStringArray (@(Get-JsonProp $cur "staleStages" @()) + @($finalStaleArr)))
                        $curBackup = [string](Get-JsonProp $cur "backupDir" "")
                        $curBackupNorm = if (-not [string]::IsNullOrWhiteSpace($curBackup)) { Resolve-NormalizedPath $curBackup } else { "" }
                        [string[]]$mergedBackupsRaw = @(ConvertTo-UniqueStringArray (@(Get-JsonProp $cur "staleBackups" @()) + @($finalStaleBackupsArr)))
                        [string[]]$mergedBackups = @($mergedBackupsRaw | Where-Object {
                            [string]::IsNullOrEmpty($curBackupNorm) -or ((Resolve-NormalizedPath $_) -ine $curBackupNorm)
                        })
                        $stateMap = @{}
                        foreach ($prop in $cur.PSObject.Properties) {
                            $stateMap[$prop.Name] = $prop.Value
                        }
                        $stateMap["staleStages"] = @($mergedStale)
                        $stateMap["staleBackups"] = @($mergedBackups)
                        Write-TxState -TxFilePath $TxFile -State $stateMap
                    }
                } catch {
                    [Console]::Error.WriteLine("[SYNC CLEANUP FAILED] Unable to record stale cleanup paths in '$TxFile': $($_.Exception.Message)")
                }
            }
        } elseif (($finalStaleArr.Count -gt 0) -or ($finalStaleBackupsArr.Count -gt 0)) {
            try {
                Write-TxState -TxFilePath $TxFile -State @{
                    version      = 1
                    plugin       = "flow-video-director"
                    runId        = if ($runId) { $runId } else { [guid]::NewGuid().ToString("N") }
                    target       = $TargetFull
                    tier         = "cleanup"
                    phase        = "cleanup_pending"
                    stageDir     = ""
                    backupDir    = ""
                    staleStages  = @($finalStaleArr)
                    staleBackups = @($finalStaleBackupsArr)
                }
            } catch {
                [Console]::Error.WriteLine("[SYNC CLEANUP FAILED] Unable to persist stale cleanup journal '$TxFile': $($_.Exception.Message)")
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
