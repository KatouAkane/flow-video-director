[CmdletBinding()]
param(
    [switch]$SkipCliSmoke
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$Stopwatch = [System.Diagnostics.Stopwatch]::StartNew()
$ProjectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path

function Resolve-PythonExe {
    $candidates = @()
    if (-not [string]::IsNullOrWhiteSpace($env:FLOW_PYTHON_BIN)) {
        $candidates += $env:FLOW_PYTHON_BIN
    }
    $candidates += (Join-Path $env:LOCALAPPDATA "Programs\Python\Python312\python.exe")
    $cmd = Get-Command python -ErrorAction SilentlyContinue
    if ($null -ne $cmd -and -not [string]::IsNullOrWhiteSpace($cmd.Source)) {
        $candidates += $cmd.Source
    }
    foreach ($candidate in $candidates) {
        if (-not [string]::IsNullOrWhiteSpace($candidate) -and (Test-Path -LiteralPath $candidate -PathType Leaf)) {
            return $candidate
        }
    }
    throw "Python 3 executable not found. Set FLOW_PYTHON_BIN or install Python 3.12."
}

$PythonExe = Resolve-PythonExe
Write-Host "[1/4] git diff --check ($ProjectRoot)"
& git -C $ProjectRoot diff --check
if ($LASTEXITCODE -ne 0) {
    throw "git diff --check failed with exit code $LASTEXITCODE."
}

Write-Host "[2/4] PowerShell AST syntax verification (*.ps1)"
$psFiles = @(Get-ChildItem -LiteralPath $ProjectRoot -Recurse -Filter "*.ps1" -File)
foreach ($file in $psFiles) {
    $tokens = $null
    $parseErrors = $null
    [void][System.Management.Automation.Language.Parser]::ParseFile($file.FullName, [ref]$tokens, [ref]$parseErrors)
    if ($null -ne $parseErrors -and $parseErrors.Count -gt 0) {
        $firstErr = $parseErrors[0]
        throw "PowerShell syntax error in '$($file.FullName)' at line $($firstErr.Extent.StartLineNumber): $($firstErr.Message)"
    }
}

Write-Host "[3/4] Offline unit tests + CLI smoke from isolated system temp CWD"
$TempWorkDir = Join-Path ([System.IO.Path]::GetTempPath()) ("fvd_check_" + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Path $TempWorkDir -Force | Out-Null
$PrevDontWriteBytecode = $env:PYTHONDONTWRITEBYTECODE
$PrevProtectedRoots = $env:FLOW_PROTECTED_ROOTS
$env:PYTHONDONTWRITEBYTECODE = "1"
if ([string]::IsNullOrWhiteSpace($env:FLOW_PROTECTED_ROOTS)) {
    $env:FLOW_PROTECTED_ROOTS = $ProjectRoot
}
try {
    Push-Location -LiteralPath $TempWorkDir
    try {
        $TestsDir = Join-Path $ProjectRoot "tests"
        & $PythonExe -B -m unittest discover -s $TestsDir -p "test_*.py" -v
        if ($LASTEXITCODE -ne 0) {
            throw "Unit test suite failed with exit code $LASTEXITCODE."
        }

        if (-not $SkipCliSmoke) {
            $CliPath = Join-Path $ProjectRoot "skills\flow-director\scripts\director_cli.py"
            $ExamplePlans = @(
                (Join-Path $ProjectRoot "schemas\example_tvc_trailer.json"),
                (Join-Path $ProjectRoot "schemas\example_live_wallpaper.json")
            )
            foreach ($planPath in $ExamplePlans) {
                & $PythonExe -B $CliPath validate --plan $planPath | Out-Null
                if ($LASTEXITCODE -ne 0) {
                    throw "CLI validate failed on '$planPath' (exit code $LASTEXITCODE)."
                }
                & $PythonExe -B $CliPath quote --plan $planPath | Out-Null
                if ($LASTEXITCODE -ne 0) {
                    throw "CLI quote failed on '$planPath' (exit code $LASTEXITCODE)."
                }
            }
        }
    } finally {
        Pop-Location
    }
} finally {
    $env:PYTHONDONTWRITEBYTECODE = $PrevDontWriteBytecode
    $env:FLOW_PROTECTED_ROOTS = $PrevProtectedRoots
    if (Test-Path -LiteralPath $TempWorkDir) {
        Remove-Item -LiteralPath $TempWorkDir -Recurse -Force -ErrorAction SilentlyContinue
    }
}

Write-Host "[4/4] Bytecode hygiene check (zero __pycache__ / *.pyc / *.pyo)"
$pycacheDirs = @(Get-ChildItem -LiteralPath $ProjectRoot -Recurse -Directory -Filter "__pycache__" -Force -ErrorAction SilentlyContinue)
$pycFiles = @(
    Get-ChildItem -LiteralPath $ProjectRoot -Recurse -File -Force -ErrorAction SilentlyContinue |
        Where-Object { $_.Extension -in @(".pyc", ".pyo") }
)
if ($pycacheDirs.Count -gt 0 -or $pycFiles.Count -gt 0) {
    throw "Bytecode residue detected under '$ProjectRoot' (__pycache__=$($pycacheDirs.Count), pyc/pyo=$($pycFiles.Count)). Always invoke Python with -B."
}

$Stopwatch.Stop()
$elapsed = [Math]::Round($Stopwatch.Elapsed.TotalSeconds, 2)
Write-Host "[CHECK PASS] flow-video-director all gates green (${elapsed}s)"
exit 0
