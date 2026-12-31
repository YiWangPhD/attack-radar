$ErrorActionPreference='Stop'
Push-Location (Split-Path $PSScriptRoot -Parent)
try {
    New-Item -ItemType Directory -Force build | Out-Null
    uv run --offline --no-project --with ziglang==0.14.1 python -m ziglang cc -Wall -Werror tests/m91_pool.c -o build/m91_pool.exe
    if ($LASTEXITCODE) { throw 'M91 compile failed' }
    & ./build/m91_pool.exe
    if ($LASTEXITCODE) { throw 'M91 channel test failed' }
} finally { Pop-Location }
