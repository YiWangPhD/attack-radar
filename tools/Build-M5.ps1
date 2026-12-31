param([ValidateSet('COEX','LIVE','DEMO','M63','M7','M72','M8','M81','M82','M83','M91','M92','M93','M94')][string]$Mode='COEX')
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
$out = Join-Path $root 'build\m5'
$src = Join-Path $root 'firmware\m5'
$extra=@()
if ($Mode -ne 'COEX') {
    $name=$Mode.ToLowerInvariant()
    $out+="-$name"
    $extra=@('--',"-Dm5_EXTRA_CONF_FILE=$name.conf")
    if ($Mode -eq 'M82') {
        $extra+='-Dm5_EXTRA_DTC_OVERLAY_FILE=m82.overlay'
        New-Item -ItemType Directory -Force "$root/.local" | Out-Null
        $header="$root/.local/radar82.h"
        if (!(Test-Path $header)) {
            $pin=[Security.Cryptography.RandomNumberGenerator]::GetInt32(100000,1000000)
            $tag=[Security.Cryptography.RandomNumberGenerator]::GetInt32(0,16777216).ToString('X6')
            "#define RADAR_PIN ${pin}U`n#define RADAR_TAG `"R$tag`"" | Out-File $header -Encoding ascii -NoClobber
        }
    }
    if ($Mode -in 'M83','M91','M92','M93','M94') { $extra+='-Dm5_EXTRA_DTC_OVERLAY_FILE=m82.overlay' }
    if ($Mode -eq 'M8') { $out+='-auto' }
}
Push-Location "$HOME\ant2\ws"
try {
    & "$HOME\ant2\nrfutil.exe" sdk-manager toolchain launch --ncs-version v3.2.4 -- west build --sysbuild -b promicro_nrf52840/nrf52840/uf2 -d $out $src @extra
    if ($LASTEXITCODE -ne 0) { throw 'M5 build failed' }
} finally { Pop-Location }
$flag=if ($Mode -eq 'M83') { 'OPEN' } elseif ($Mode -in 'M81','M82') { 'FOURTEEN' } elseif ($Mode -eq 'M8') { 'STANDALONE' } elseif ($Mode -eq 'M72') { 'FOUR' } elseif ($Mode -eq 'M63') { 'MAP' } elseif ($Mode -eq 'M7') { 'DISCOVERY' } else { $Mode }
if ($Mode -eq 'M91') { $flag='RECYCLE' }
if ($Mode -eq 'M92') { $flag='BEHAVIOR' }
if ($Mode -eq 'M93') { $flag='RANKING' }
if ($Mode -eq 'M94') { $flag='BLE_V5' }
if (!(Select-String -Quiet -LiteralPath "$out\m5\zephyr\.config" -Pattern "^CONFIG_RADAR_$flag=y$")) {
    throw "Wrong M5 mode, expected $Mode"
}
if ($Mode -in 'M82','M83','M91','M92','M93','M94' -and (Get-Item "$out/m5/zephyr/zephyr.bin").Length -gt 0x83000) { throw 'NVS overlap' }
& "$HOME\.local\bin\python3.11.exe" -I "$root\tools\inspect_uf2.py" "$out\m5\zephyr\zephyr.uf2"
if ($LASTEXITCODE -ne 0) { throw 'Invalid UF2' }
