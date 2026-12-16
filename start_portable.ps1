param(
    [string]$DbPath = ""
)

$ErrorActionPreference = "Stop"
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $ScriptDir

if (-not (Test-Path ".\venv\Scripts\python.exe")) {
    Write-Host "[INFO] Creating virtual environment..."
    python -m venv venv
    Write-Host "[INFO] Installing dependencies from requirements-local.txt..."
    .\venv\Scripts\pip.exe install -r requirements-local.txt
}

if ($DbPath -ne "") {
    $env:CME_DB_PATH = $DbPath
    Write-Host "[INFO] Using custom SQLite database: $env:CME_DB_PATH"
}

try {
    $null = Invoke-RestMethod -Uri "http://127.0.0.1:11434/api/tags" -Method Get -TimeoutSec 2
    Write-Host "[INFO] Local Ollama detected at http://127.0.0.1:11434"
} catch {
    Write-Host "[WARN] Local Ollama not reachable at http://127.0.0.1:11434. Deterministic chatbot commands will still work; start Ollama with 'gemma2:2b' for conversational fallback."
}

.\venv\Scripts\python.exe run_server.py
