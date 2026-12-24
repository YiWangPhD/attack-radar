param([ValidateSet('Demo','Test','Live')][string]$Mode='Demo',[switch]$Run,[switch]$M3,[switch]$M5,[switch]$M61,[switch]$M63)
$ErrorActionPreference='Stop'
if ($M63 -and ($M5 -or $M3 -or $M61 -or $Mode -eq 'Demo')) { throw 'Use M63 alone with Live or Test' }
if ($M61 -and ($M3 -or $M5 -or $Mode -eq 'Demo')) { throw 'Use M61 alone with Live or Test' }
if ($M3 -and $M5) { throw 'Select one bridge version' }
if ($M5 -and $Mode -eq 'Demo') { throw 'Use Live for M5 hardware, Test for simulator' }
if ($Run -and $Mode -eq 'Live') { throw 'Use Demo for simulation' }
$root=Split-Path $PSScriptRoot -Parent
$settings=Get-Content "$root\.vscode\settings.json" -Raw | ConvertFrom-Json
$sdk=(Get-Content "$env:APPDATA\Garmin\ConnectIQ\current-sdk.cfg" -Raw).Trim()
$out=Join-Path $root "build\m2\$Mode"
if ($M3) {
    if ($Mode -eq 'Demo') { throw 'Choose Test or Live for M3' }
    $out=Join-Path $root "build\m3-ciq\$Mode"
}
if ($M5) { $out=Join-Path $root "build\m5-ciq\$Mode" }
if ($M63) { $out=Join-Path $root "build\m63-ciq\$Mode" }
if ($M61) { $out=Join-Path $root "build\m61-ciq\$Mode" }
New-Item -ItemType Directory -Path $out -Force | Out-Null
$prg=Join-Path $out 'AttackRadar.prg'
if ($M3) { $prg=Join-Path $out 'RadarM3.prg' }
if ($M5) { $prg=Join-Path $out 'RadarM5.prg' }
if ($M63) { $prg=Join-Path $out 'RadarM63.prg' }
if ($M61) { $prg=Join-Path $out 'RadarM61.prg' }
$old=$env:Path
try {
    $env:Path="$($settings.'monkeyC.javaPath')\bin;$sdk\bin;$old"
    $flags=@()
    $project='sim'
    if ($Mode -eq 'Test') { $flags+='-t' }
    if ($Mode -eq 'Live') { $project='monkey'; $flags+='-r' }
    if ($M3) { $project=if ($Mode -eq 'Test') { 'm3test' } else { 'm3' } }
    if ($M5) { $project=if ($Mode -eq 'Test') { 'm5test' } else { 'm5' } }
    if ($M63) { $project=if ($Mode -eq 'Test') { 'm63test' } else { 'm63' } }
    if ($M61) { $project=if ($Mode -eq 'Test') { 'm61test' } else { 'm61' } }
    & "$sdk\bin\monkeyc.bat" -d edge840 -f "$root\ciq\$project.jungle" -y $settings.'monkeyC.developerKeyPath' -o $prg -w @flags
    if ($LASTEXITCODE -ne 0 -or !(Test-Path $prg)) { throw 'Build failed' }
    Write-Output $prg
    if ($Run) {
        $exe=Join-Path $sdk 'bin\simulator.exe'
        function Get-RadarSimulator { Get-Process simulator -ErrorAction Ignore | Where-Object { $_.Path -eq $exe } }
        $sim=Get-RadarSimulator | Select-Object -First 1
        if (!$sim) { $sim=Start-Process -FilePath $exe -WindowStyle Hidden -PassThru; Start-Sleep -Seconds 5 }
        if ($sim.HasExited) { throw 'Simulator exited' }
        $argsForRun=@($prg,'edge840')
        if ($Mode -eq 'Test') { $argsForRun+='/t' }
        # monkeydo can return zero even when a test throws on the simulator.
        if ($Mode -eq 'Test') {
            $result = & "$sdk\bin\monkeydo.bat" @argsForRun
            $exitCode = $LASTEXITCODE
            $result
            if ($exitCode -ne 0 -or !($result -match '^\s*PASSED \(passed=[1-9]\d*, failed=0, errors=0\)\s*$')) {
                throw 'Simulator tests failed or did not complete'
            }
        } else {
            & "$sdk\bin\monkeydo.bat" @argsForRun
        }
        if ($LASTEXITCODE) { throw 'Simulator failed' }
    }
} finally { $env:Path=$old }
