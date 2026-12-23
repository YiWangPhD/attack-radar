$ErrorActionPreference='Stop'
$root=Split-Path $PSScriptRoot -Parent
Push-Location $root
try {
    New-Item -ItemType Directory -Path build/m3-host -Force | Out-Null
    uv run --no-project --with ziglang==0.14.1 python -m ziglang cc -Wall -Werror tests/m3_vectors.c -o build/m3-host/vectors.exe
    if ($LASTEXITCODE) { throw 'C build failed' }
    & "$HOME\.local\bin\python3.11.exe" -m tests.m3_vectors
    if ($LASTEXITCODE) { throw 'Reference check failed' }
    & "$root\tools\Build-M2.ps1" -M3 -Mode Test -Run
} finally { Pop-Location }
