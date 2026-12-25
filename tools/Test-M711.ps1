param([ValidateRange(3,900)][int]$Samples=45)
$ErrorActionPreference='Stop'
$fields='Meter,Rx,Page,Rx16,Event16,RawW,RawRpm,RawZero,NewZero,Dup,Late,NewW,NewRpm,RxMs,WMs,RpmMs,W,Rpm,Rssi,Quality'.Split(',')
& "$PSScriptRoot/Test-M0.ps1" -Samples $Samples | ForEach-Object {
    if ($_ -notmatch ' seq=(\d+) ms=(\d+) mode=M7 .* ok=(\d) .* bound=1 link=(\d) sub=(\d) sent=(\d+) err=(\d+) ch=(\d)/(\d) counts=\S+ d1=(\S+) d2=(\S+)$') {
        throw 'Expected M7.1.1 with active roster'
    }
    for ($i=0;$i -lt 2;$i++) {
        $values=$Matches[10+$i].Split(',')
        $row=[ordered]@{Seq=$Matches[1];Ms=$Matches[2];Ok=$Matches[3];Link=$Matches[4];Sub=$Matches[5]
            Sent=$Matches[6];Errors=$Matches[7];Slot=('P0'+($i+1));Channel=$Matches[8+$i];Meter=$values[0]}
        for ($j=1;$j -lt $fields.Length;$j++) { $row[$fields[$j]]=[int]$values[$j] }
        $row.State=if ($row.Ok -ne '1') {'FAULT'} elseif ($row.Meter -eq '-') {'WAIT'}
            elseif ($row.Quality -band 128) {'CONFLICT'} elseif ($row.RxMs -lt 0) {'SEARCH'}
            elseif ($row.Quality -band 64) {'OFFLINE'} elseif ($row.W -eq -999) {'NO_W'} else {'LIVE'}
        [pscustomobject]$row
    }
}
