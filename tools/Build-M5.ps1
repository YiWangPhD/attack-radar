param([ValidateSet('COEX','LIVE','DEMO','M63','M7')][string]$Mode='COEX')
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
$out = Join-Path $root 'build\m5'
$src = Join-Path $root 'firmware\m5'
$extra=@()
if ($Mode -ne 'COEX') {
    $name=$Mode.ToLowerInvariant()
    $out+="-$name"
    $extra=@('--',"-Dm5_EXTRA_CONF_FILE=$name.conf")
}
Push-Location "$HOME\ant2\ws"
try {
    & "$HOME\ant2\nrfutil.exe" sdk-manager toolchain launch --ncs-version v3.2.4 -- west build --sysbuild -b promicro_nrf52840/nrf52840/uf2 -d $out $src @extra
    if ($LASTEXITCODE -ne 0) { throw 'M5 build failed' }
} finally { Pop-Location }
$flag=if ($Mode -eq 'M63') { 'MAP' } elseif ($Mode -eq 'M7') { 'DISCOVERY' } else { $Mode }
if (!(Select-String -Quiet -LiteralPath "$out\m5\zephyr\.config" -Pattern "^CONFIG_RADAR_$flag=y$")) {
    throw "Wrong M5 mode, expected $Mode"
}
& "$HOME\.local\bin\python3.11.exe" -I "$root\tools\inspect_uf2.py" "$out\m5\zephyr\zephyr.uf2"
if ($LASTEXITCODE -ne 0) { throw 'Invalid UF2' }
