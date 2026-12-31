param(
    [ValidateSet('edge840','edge850','edge1040','edge1050','edge1060','all')]
    [string]$Device='edge840',
    [switch]$Test,
    [switch]$M90,
    [switch]$M95,
    [switch]$M96,
    [switch]$M97,
    [switch]$Run
)
$ErrorActionPreference='Stop'
$root=Split-Path $PSScriptRoot -Parent
$cfg=Get-Content "$root/.vscode/settings.json" -Raw | ConvertFrom-Json
$sdk=(Get-Content "$env:APPDATA/Garmin/ConnectIQ/current-sdk.cfg" -Raw).Trim()
$targets=@('edge840','edge850','edge1040','edge1050','edge1060')
if ($Device -ne 'all') { $targets=@($Device) }
if ($Device -eq 'all' -and $Run -and !$Test) { throw 'Select one device for preview.' }
$old=$env:Path
if (($M90 -and $M95) -or ($M96 -and ($M90 -or $M95))) { throw 'Choose one UI target.' }
$project=if ($M96) { 'm96' } elseif ($M95) { 'm95' } elseif ($M90) { 'm90' } else { 'ui1' }
$jungle=$project
if ($M97) {
    if ($project -ne 'ui1' -or $Device -ne 'edge840' -or ($Run -and !$Test)) { throw 'Use -M97 for Edge 840 build or -M97 -Test -Run.' }
    $project='m97'
    $jungle=if ($Test) { 'test' } else { 'm97' }
}
if ($M96 -and $Test) { $jungle='test' }
elseif ($M96 -and $Run) { $jungle='preview' }
try {
    $env:Path="$($cfg.'monkeyC.javaPath')\bin;$sdk\bin;$old"
    foreach ($target in $targets) {
        $out="$root/build/$project/$target"
        New-Item -ItemType Directory -Force -Path $out | Out-Null
        $prg="$out/RadarUI1.prg"
        if ($M90) { $prg="$out/RadarM90.prg" }
        if ($M95) { $prg="$out/RadarM95.prg" }
        if ($M96) { $prg="$out/RadarM96.prg" }
        if ($M97) { $prg="$out/RadarM97.prg" }
        $flags=@('-r')
        if ($Run -and !$Test) { $prg="$out/Preview.prg"; $flags=@() }
        if ($Test) { $prg="$out/UI1Test.prg"; $flags=@('-t') }
        & "$sdk/bin/monkeyc.bat" -d $target -f "$root/ciq/$project/$jungle.jungle" -y $cfg.'monkeyC.developerKeyPath' -o $prg -w @flags
        if ($LASTEXITCODE -ne 0 -or !(Test-Path $prg)) { throw "Build failed for $target" }
        Write-Output $prg
        if (!$Run) { continue }
        $exe=Join-Path $sdk 'bin\simulator.exe'
        $sim=Get-Process simulator -ErrorAction Ignore | Where-Object { $_.Path -eq $exe } | Select-Object -First 1
        if (!$sim) {
            $sim=Start-Process -FilePath $exe -WindowStyle Hidden -PassThru
            Start-Sleep -Seconds 5
        }
        if ($sim.HasExited) { throw 'Simulator exited' }
        if ($Test) {
            $lines=& "$sdk/bin/monkeydo.bat" $prg $target /t
            $exitCode=$LASTEXITCODE
            $lines
            if ($exitCode -ne 0 -or !($lines -match '^\s*PASSED \(passed=[1-9]\d*, failed=0, errors=0\)\s*$')) {
                throw "Tests failed for $target"
            }
        } else {
            & "$sdk/bin/monkeydo.bat" $prg $target
            if ($LASTEXITCODE) { throw 'Preview failed' }
        }
    }
} finally { $env:Path=$old }
