$ErrorActionPreference='Stop'
Push-Location (Split-Path $PSScriptRoot -Parent)
try {
    New-Item -ItemType Directory -Force build | Out-Null
    uv run --offline --no-project --with ziglang==0.14.1 python -m ziglang cc -Wall -Werror tests/m94_wire.c -o build/m94_wire.exe
    if ($LASTEXITCODE) { throw 'M94 compile failed' }
    $actual=@(& ./build/m94_wire.exe)
    if ($LASTEXITCODE) { throw 'M94 timing or queue check failed' }
    $fixtures=Get-Content tests/fixtures/m90.json -Raw | ConvertFrom-Json
    $expected=@($fixtures.status) + @($fixtures.frames | ForEach-Object { $_.packets })
    if ($actual.Count -ne $expected.Count) { throw 'Wrong notification count' }
    for ($i=0;$i -lt $expected.Count;$i++) {
        if ($actual[$i] -cne $expected[$i]) { throw "Wire mismatch at index $i" }
    }
    "PASS v5 Status + $($fixtures.frames.Count) frames, $($actual.Count-1) notifications byte-identical to M90"
    'PASS 500 ms slots, skipped slot, wrap, pending replacement and abort'
    uv run --offline --no-project --with ziglang==0.14.1 python -m ziglang cc -Wall -Werror tests/m910_recovery.c -o build/m910_recovery.exe
    if ($LASTEXITCODE) { throw 'Recovery test compile failed' }
    & ./build/m910_recovery.exe
    if ($LASTEXITCODE) { throw 'Recovery regression failed' }
} finally { Pop-Location }
