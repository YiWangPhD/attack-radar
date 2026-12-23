$ErrorActionPreference='Stop'
Push-Location (Split-Path $PSScriptRoot -Parent)
try {
    & "$PSScriptRoot\Test-M5Offline.ps1"
    New-Item -ItemType Directory -Force build/m3-host | Out-Null
    uv run --offline --no-project --with ziglang==0.14.1 python -m ziglang cc -Wall -Werror tests/m3_vectors.c -o build/m3-host/vectors.exe
    if ($LASTEXITCODE) { throw 'M3 C vectors failed' }
    & "$HOME\.local\bin\python3.11.exe" -m tests.m3_vectors
    if ($LASTEXITCODE) { throw 'M3 reference vectors failed' }
    & "$PSScriptRoot\Build-M2.ps1" -M3 -Mode Test -Run
    & "$PSScriptRoot\Build-M2.ps1" -M5 -Mode Test -Run
} finally { Pop-Location }
