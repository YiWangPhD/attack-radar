$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
$out = Join-Path $root 'build\m0'
$src = Join-Path $root 'firmware\m0'
Push-Location "$HOME\ant2\ws"
try {
    & "$HOME\ant2\nrfutil.exe" sdk-manager toolchain launch --ncs-version v3.2.4 -- west build --sysbuild -b promicro_nrf52840/nrf52840/uf2 -d $out $src
    if ($LASTEXITCODE -ne 0) { throw 'M0 build failed' }
} finally { Pop-Location }
& "$HOME\.local\bin\python3.11.exe" -I "$root\tools\inspect_uf2.py" "$out\m0\zephyr\zephyr.uf2"
if ($LASTEXITCODE -ne 0) { throw 'Invalid UF2' }
