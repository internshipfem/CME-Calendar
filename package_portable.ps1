$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$DistDir = Join-Path $Root "dist"
$StageDir = Join-Path $Root "build\portable_stage"
$ZipPath = Join-Path $DistDir "CME-Calendar-Portable.zip"

New-Item -ItemType Directory -Force -Path $DistDir | Out-Null
if (Test-Path $StageDir) { Remove-Item $StageDir -Recurse -Force }
New-Item -ItemType Directory -Force -Path $StageDir | Out-Null

# Top-level application & docs files (explicitly excluding db.sqlite3, .git, venv, scratch)
$topFiles = @(
    "manage.py",
    "run_server.py",
    "start_portable.ps1",
    "requirements.txt",
    "requirements-local.txt",
    "README.md",
    "USER_GUIDE.md"
)
foreach ($f in $topFiles) {
    $src = Join-Path $Root $f
    if (Test-Path $src) {
        Copy-Item $src -Destination (Join-Path $StageDir $f)
    }
}

# Copy config/ and cal/ excluding __pycache__ and *.pyc
foreach ($dir in @("config", "cal")) {
    $srcDir = Join-Path $Root $dir
    $dstDir = Join-Path $StageDir $dir
    Get-ChildItem -Path $srcDir -Recurse -File | Where-Object {
        $_.FullName -notmatch "\\__pycache__\\" -and $_.Extension -notin @(".pyc", ".pyo")
    } | ForEach-Object {
        $rel = $_.FullName.Substring($srcDir.Length + 1)
        $target = Join-Path $dstDir $rel
        $parent = Split-Path -Parent $target
        if (-not (Test-Path $parent)) { New-Item -ItemType Directory -Force -Path $parent | Out-Null }
        Copy-Item $_.FullName -Destination $target
    }
}

if (Test-Path $ZipPath) { Remove-Item $ZipPath -Force }
Compress-Archive -Path (Join-Path $StageDir "*") -DestinationPath $ZipPath -CompressionLevel Optimal
Remove-Item $StageDir -Recurse -Force

$zipInfo = Get-Item $ZipPath
Write-Host "Created portable ZIP: $($zipInfo.FullName) ($($zipInfo.Length) bytes)"
