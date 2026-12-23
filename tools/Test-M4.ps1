param(
    [ValidateSet('Status','Probe','Clear','Bind','Self','Second','Watch')][string]$Mode='Status',
    [ValidateRange(3,900)][int]$Seconds=15,
    [ValidatePattern('^[a-zA-Z0-9_-]+$')][string]$Record
)
$ErrorActionPreference='Stop'
$root=Split-Path $PSScriptRoot -Parent
$options=@{Samples=$Seconds}
if ($Record -and $Mode -ne 'Watch') { throw 'Record is only allowed in Watch mode' }
switch ($Mode) {
    Probe { $options.M4Command='PROBE'; $options.Samples=14 }
    Second { $options.M4Command='SECOND'; $options.Samples=14 }
    Clear { $options.M4Command='CLEAR'; $options.Samples=3 }
    { $_ -in 'Self','Bind' } {
        $pair=Get-Content -LiteralPath "$root\.local\meters.local.json" -Raw | ConvertFrom-Json
        $keys=@($pair.A)
        if ($Mode -eq 'Bind') { $keys+=$pair.B }
        $numbers=foreach ($key in $keys) {
            if ($key.num -notmatch '^[1-9]\d{0,4}$' -or [int]$key.num -gt 65534 -or
                $key.tx -notmatch '^[1-9]\d{0,2}$' -or [int]$key.tx -gt 255 -or $key.type -ne 11) {
                throw 'Invalid Bicycle Power identity'
            }
            $key.num
            $key.tx
        }
        if ($Mode -eq 'Bind' -and $pair.A.num -eq $pair.B.num) { throw 'Ambiguous device numbers' }
        $options.M4Command=$Mode.ToUpperInvariant()+' '+($numbers -join ' ')
        $options.Samples=4
    }
}
if ($Record) {
    $path=Join-Path $root ('.local\m4-'+(Get-Date -Format 'yyyyMMdd-HHmmss-fff')+'-'+$Record+'.log')
    if (Test-Path -LiteralPath $path) { throw 'Capture exists' }
}
$index=0
$found=$false
& "$PSScriptRoot\Test-M0.ps1" @options | ForEach-Object {
    $index++
    if ($_ -notmatch '^AR M4 .* ant=0 state=2 ok=1 sid=(\d+) bound=([01])') { throw 'M4 scanner unavailable' }
    if ($index -gt 1 -and $sid -ne $Matches[1]) { throw 'Board restarted' }
    $sid=$Matches[1]
    $bound=$Matches[2]
    $clean=$_ -replace '^AR M4 .*? seq=', 'seq='
    if ($Mode -in 'Probe','Second') {
        if ($clean -match ' probe=(none|ambiguous|\d+,11,\d+)( |$)') {
            $found=$true
            $Matches[1]
        }
    } elseif ($Mode -eq 'Watch' -or ($Mode -in 'Bind','Self' -and $index -gt 1)) {
        if ($clean -notmatch ' scope=([12]) ') { throw 'Missing scope' }
        $scope=$Matches[1]
        if (($Mode -eq 'Bind' -and $scope -ne 2) -or ($Mode -eq 'Self' -and $scope -ne 1)) { throw 'Wrong scope' }
        if ($bound -ne '1' -or $clean -notmatch ' counts=(-?\d+/-?\d+/-?\d+) mask=(-?\d+) A=([0-9a-f,-]+) B=([0-9a-f,-]+)$') {
            throw 'Missing pair or incomplete USB frame'
        }
        $counts=$Matches[1]
        $mask=$Matches[2]
        $fields=@($Matches[3],$Matches[4])
        $summary=foreach ($field in $fields) {
            $v=$field.Split(',')
            if ($v.Count -ne 19 -or $v[16] -notmatch '^[0-9a-f]{64}$') { throw 'Invalid meter record' }
            $pages=for ($j=0;$j -lt 32;$j++) {
                $bits=[Convert]::ToInt32($v[16].Substring($j*2,2),16)
                if ($bits) { for ($k=0;$k -lt 8;$k++) { if ($bits -band (1 -shl $k)) { '{0:X2}' -f (8*$j+$k) } } }
            }
            'rx={0} new={1} pages={2} q={3} W/rpm/dBm={4}' -f $v[0],$v[1],($pages -join '+'),$v[4],(($v[5..7] -join '/') -replace '-999','--')
        }
        if ($Record) { Add-Content -LiteralPath $path -Value $clean -Encoding ascii }
        $channel=($clean -split ' channels=')[-1].Split(' ')[0]
        "$index scope=$scope ch=$channel $counts mask=$mask A $($summary[0]) B $($summary[1])"
    } elseif ($Mode -notin 'Bind','Self') {
        if ($Mode -eq 'Clear' -and $index -gt 1 -and $bound -ne '0') { throw 'Clear failed' }
        ($clean -split ' probe=| counts=')[0]
    }
}
if ($Mode -in 'Probe','Second' -and !$found) { throw 'No probe reply' }
