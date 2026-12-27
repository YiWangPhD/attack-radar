param(
    [ValidateSet('edge840','edge850','edge1040','edge1050','edge1060','all')]
    [string]$Device='edge840',
    [switch]$Test,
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
try {
    $env:Path="$($cfg.'monkeyC.javaPath')\bin;$sdk\bin;$old"
    foreach ($target in $targets) {
        $out="$root/build/ui1/$target"
        New-Item -ItemType Directory -Force -Path $out | Out-Null
        $prg="$out/RadarUI1.prg"
        $flags=@('-r')
        if ($Run -and !$Test) { $prg="$out/Preview.prg"; $flags=@() }
        if ($Test) { $prg="$out/UI1Test.prg"; $flags=@('-t') }
        & "$sdk/bin/monkeyc.bat" -d $target -f "$root/ciq/ui1/ui1.jungle" -y $cfg.'monkeyC.developerKeyPath' -o $prg -w @flags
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
