<#
.SYNOPSIS
    CLI launcher untuk Vision Node yang otomatis memuat virtual environment (.venv).
.EXAMPLE
    .\vision.ps1                       # Buka menu interaktif
    .\vision.ps1 run                   # Jalankan Vision Node (MQTT Live)
    .\vision.ps1 run --dry-run         # Jalankan Vision Node mode dry-run
    .\vision.ps1 enroll --user andi    # Rekam dataset wajah user
    .\vision.ps1 download              # Unduh model ONNX YuNet & SFace
    .\vision.ps1 test                  # Jalankan unit & smoke test
#>

[CmdletBinding()]
param(
    [Parameter(Position = 0)]
    [string]$Command = "menu",

    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$ForwardArgs
)

$ErrorActionPreference = "Stop"
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$VenvDir = Join-Path $ScriptDir ".venv"
$VenvPython = Join-Path $VenvDir "Scripts\python.exe"
$Requirements = Join-Path $ScriptDir "requirements.txt"

function Ensure-Venv {
    if (Test-Path $VenvPython) {
        return
    }

    Write-Host "[SETUP] Virtual environment .venv belum ditemukan. Membuat .venv..." -ForegroundColor Cyan
    if (Get-Command uv -ErrorAction SilentlyContinue) {
        & uv venv --python 3.12 $VenvDir
        & uv pip install --python $VenvPython -r $Requirements
    } else {
        & python -m venv $VenvDir
        & $VenvPython -m pip install -r $Requirements
    }

    if (-not (Test-Path $VenvPython)) {
        throw "Gagal membuat virtual environment di $VenvDir"
    }
}

Ensure-Venv

Push-Location $ScriptDir
try {
    switch ($Command.ToLowerInvariant()) {
        "menu"     { & $VenvPython "launcher.py" @ForwardArgs }
        "run"      { & $VenvPython "main.py" @ForwardArgs }
        "dry-run"  { & $VenvPython "main.py" "--dry-run" @ForwardArgs }
        "headless" { & $VenvPython "main.py" "--no-gui" @ForwardArgs }
        "enroll"   { & $VenvPython "enroll.py" @ForwardArgs }
        "download" { & $VenvPython "download_models.py" @ForwardArgs }
        "test"     { & $VenvPython -m unittest "test_vision_node.py" -v @ForwardArgs }
        "help" {
            Write-Host "Penggunaan: .\vision.ps1 [menu|run|dry-run|headless|enroll|download|test] [argumen tambahan]"
        }
        default {
            Write-Host "[ERROR] Perintah tidak dikenal: '$Command'" -ForegroundColor Red
            Write-Host "Gunakan: .\vision.ps1 [menu|run|dry-run|headless|enroll|download|test]"
            exit 1
        }
    }
    exit $LASTEXITCODE
} finally {
    Pop-Location
}
