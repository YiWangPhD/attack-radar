$ErrorActionPreference='Stop'
Push-Location (Split-Path $PSScriptRoot -Parent)
try {
    New-Item -ItemType Directory -Force build | Out-Null
    uv run --offline --no-project --with ziglang==0.14.1 python -m ziglang cc -Wall -Werror tests/m92_behavior.c -o build/m92_behavior.exe
    if ($LASTEXITCODE) { throw 'M92 compile failed' }
    & ./build/m92_behavior.exe
    if ($LASTEXITCODE) { throw 'M92 behavior test failed' }
} finally { Pop-Location }
