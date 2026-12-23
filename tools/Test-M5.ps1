param([ValidateRange(12,1200)][int]$Seconds=30)
$ErrorActionPreference='Stop'
function Read-Coexistence {
    $lines=@(& "$PSScriptRoot\Test-M0.ps1" -Samples 3)
    foreach ($line in $lines) {
        if ($line -notmatch '^AR M5 .* mode=COEX ant=0 state=2 ok=1 ble=0 sid=(\d+) bound=1 link=[01] sub=[01] sent=(\d+) err=0 ch=0/0 counts=2/1/2$') {
            throw 'M5 COEX heartbeat failed'
        }
        if ($sidLocal -and $sidLocal -ne $Matches[1]) { throw 'Session changed during USB check' }
        $sidLocal=$Matches[1]
        $sent=[long]$Matches[2]
    }
    [pscustomobject]@{Session=$sidLocal; Sent=$sent}
}
$before=Read-Coexistence
"USB verified M5 COEX, ANT searching, BLE ready. Sent=$($before.Sent)"
uv run --offline --no-project --with 'bleak==1.1.1' python "$PSScriptRoot\probe_m5.py" $before.Session $Seconds
if ($LASTEXITCODE) { throw 'BLE probe failed' }
$after=Read-Coexistence
if ($after.Session -ne $before.Session -or $after.Sent-$before.Sent -lt $Seconds-1) { throw 'Session reset or send count mismatch' }
"USB session stable, ANT searching, sent delta=$($after.Sent-$before.Sent)"
