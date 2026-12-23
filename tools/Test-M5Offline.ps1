$ErrorActionPreference='Stop'
Push-Location (Split-Path $PSScriptRoot -Parent)
try {
    New-Item -ItemType Directory -Force build |Out-Null
    foreach ($target in 'm4_meter','m5_vectors') {
        uv run --offline --no-project --with ziglang==0.14.1 python -m ziglang cc -Wall -Werror "tests/$target.c" -o "build/$target.exe"
        if ($LASTEXITCODE) {throw "$target compile failed"}
    }
    & ./build/m4_meter.exe
    if ($LASTEXITCODE) {throw 'M4 core failed'}
    & "$HOME/.local/bin/python3.11.exe" -m tests.m5_vectors
    if ($LASTEXITCODE) {throw 'M5 wire check failed'}
    & "$HOME/.local/bin/python3.11.exe" -m unittest discover -s tests -q
    if ($LASTEXITCODE) {throw 'Regression failed'}
} finally {Pop-Location}
