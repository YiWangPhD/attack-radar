param([ValidateRange(3,900)][int]$Samples=45)
$ErrorActionPreference='Stop'
$fields='Meter,Rx,Page,Rx16,Event16,RawW,RawRpm,RawZero,NewZero,Dup,Late,NewW,NewRpm,RxMs,WMs,RpmMs,W,Rpm,Rssi,Quality'.Split(',')
& "$PSScriptRoot/Test-M0.ps1" -Samples $Samples | ForEach-Object {
    $parts=$_ -split ' d\d+='
    if ($parts[0] -notmatch ' seq=(\d+) ms=(\d+) mode=M(?:72?|8[123]?) .* ok=(\d) .* bound=1 link=(\d) sub=(\d) sent=(\d+) err=(\d+) ch=([\d/]+) counts=\S+(?: extra=([\d/]+) (?:approved=[234]|auto=4|auto=14(?: saved=([01]) auth=([01]))?))?$') {
        throw 'Expected active M7.1.1, M7.2, M8, M8.1 M8.2 or M8.3'
    }
    $channels=$Matches[8].Split('/')
    if ($Matches.ContainsKey(9)) { $channels+=$Matches[9].Split('/') }
    $slots=$channels.Count
    if ($parts.Count -ne 1+$slots) { throw 'Incomplete meter diagnostics' }
    for ($i=0;$i -lt $slots;$i++) {
        $values=$parts[1+$i].Split(',')
        $row=[ordered]@{Seq=$Matches[1];Ms=$Matches[2];Ok=$Matches[3];Link=$Matches[4];Sub=$Matches[5]
            Saved=$Matches[10];Auth=$Matches[11];Sent=$Matches[6];Errors=$Matches[7];Slot=('P{0:D2}' -f ($i+1));Channel=$channels[$i];Meter=$values[0]}
        for ($j=1;$j -lt $fields.Length;$j++) { $row[$fields[$j]]=[int]$values[$j] }
        $row.State=if ($row.Ok -ne '1') {'FAULT'} elseif ($row.Meter -eq '-') {'WAIT'}
            elseif ($row.Quality -band 128) {'CONFLICT'} elseif ($row.RxMs -lt 0) {'SEARCH'}
            elseif ($row.Quality -band 64) {'OFFLINE'} elseif ($row.W -eq -999) {'NO_W'} else {'LIVE'}
        [pscustomobject]$row
    }
}
