param([ValidateRange(3,900)][int]$Samples=45)
$ErrorActionPreference='Stop'
$fields='Meter,Rx,Page,Rx16,Event16,RawW,RawRpm,RawZero,NewZero,Dup,Late,NewW,NewRpm,RxMs,WMs,RpmMs,W,Rpm,Rssi,Quality'.Split(',')
& "$PSScriptRoot/Test-M0.ps1" -Samples $Samples | ForEach-Object {
    $parts=$_ -split ' d\d+='
    if ($parts[0] -notmatch ' seq=(\d+) ms=(\d+) mode=M(?:72?|8[123]?|9[1234]) .* ok=(\d) .* bound=1 link=(\d) sub=(\d) sent=(\d+) err=(\d+) ch=([\d/]+) counts=\S+(?: extra=([\d/]+) (?:approved=[234]|auto=4|auto=14(?: saved=([01]) auth=([01])| wait=(\d+) freed=(\d+) failures=(\d+) ids=([\d/]+)(?: badges=([\d/]+)(?: avg=(\d+)/(\d+)/(\d+) valid=(\d+) events=(\d+) top=([\d/]+)(?: replaced=(\d+))?)?)?)?))?$') {
        throw 'Expected active M7, M8 or M9 discovery firmware'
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
        if ($Matches.ContainsKey(15)) {
            $row.SourceId=[int]$Matches[15].Split('/')[$i]
            $row.Waiting=[int]$Matches[12]
            $row.Released=[int]$Matches[13]
            $row.Failures=[int]$Matches[14]
        }
        if ($Matches.ContainsKey(16)) {
            $display=[int]$Matches[16].Split('/')[$i]
            $row.Behavior=$display -band 15
            $row.Preview=[bool]($display -band 64)
        }
        if ($Matches.ContainsKey(22)) {
            $row.AvgW=if ($Matches[17] -ne '65535') { [int]$Matches[17] }
            $row.Avg60W=if ($Matches[18] -ne '65535') { [int]$Matches[18] }
            $row.AvgRpm=if ($Matches[19] -ne '255') { [int]$Matches[19] }
            $row.ValidCount=[int]$Matches[20]
            $row.EventCount=[int]$Matches[21]
            $row.Top6=$Matches[22]
            $place=[array]::IndexOf($row.Top6.Split('/'),[string]$row.SourceId)
            $row.Rank=if ($row.SourceId -and $place -ge 0) { $place+1 }
        }
        if ($Matches.ContainsKey(23)) { $row.Replaced=[int]$Matches[23] }
        $row.State=if ($row.Ok -ne '1') {'FAULT'} elseif ($row.Meter -eq '-') {'WAIT'}
            elseif ($row.Meter -eq 'L') {'LOST'} elseif ($row.Meter -eq 'C') {'CLOSING'} elseif ($row.Meter -eq 'O') {'OPENING'}
            elseif ($row.Quality -band 128) {'CONFLICT'} elseif ($row.RxMs -lt 0) {'SEARCH'}
            elseif ($row.Quality -band 64) {'OFFLINE'} elseif ($row.W -eq -999) {'NO_W'} else {'LIVE'}
        [pscustomobject]$row
    }
}
