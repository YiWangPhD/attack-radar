$ErrorActionPreference='Stop'
Push-Location (Split-Path $PSScriptRoot -Parent)
try {
    New-Item -ItemType Directory -Force build | Out-Null
    uv run --offline --no-project --with ziglang==0.14.1 python -m ziglang cc -Wall -Werror tests/m93_ranking.c -o build/m93_ranking.exe
    if ($LASTEXITCODE) { throw 'M93 compile failed' }
    & ./build/m93_ranking.exe
    if ($LASTEXITCODE) { throw 'M93 ranking test failed' }
} finally { Pop-Location }
