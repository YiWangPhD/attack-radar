param([ValidateRange(3,900)][int]$Samples=15, [switch]$EnterUF2, [switch]$M3, [switch]$BindM5, [switch]$AllowM7, [switch]$AllowM72,
      [ValidatePattern('^(PROBE|CLEAR|SECOND|SELF [0-9]+ [0-9]+|BIND [0-9]+ [0-9]+ [0-9]+ [0-9]+)$')][string]$M4Command)
if ($AllowM72) {
    if ($AllowM7) { throw 'Select one roster version' }
    $AllowM7=$true
}
if ($M4Command -and ($M3 -or $EnterUF2)) { throw 'Incompatible modes' }
$ErrorActionPreference='Stop'
$root=Split-Path $PSScriptRoot -Parent
if ($BindM5 -or $AllowM7) {
    if (($BindM5 -and $AllowM7) -or $EnterUF2 -or $M3 -or $M4Command) { throw 'Incompatible modes' }
    $pair=Get-Content -LiteralPath "$root\.local\meters.local.json" -Raw | ConvertFrom-Json
    $keys=@($pair.A,$pair.B)
    if ($AllowM72) {
        if ($pair.D -and !$pair.C) { throw 'C required before D' }
        if ($pair.C) { $keys+=$pair.C }
        if ($pair.D) { $keys+=$pair.D }
    }
    $ids=foreach ($key in $keys) {
        if ($key.type -ne 11 -or $key.num -notmatch '^[1-9]\d{0,4}$' -or [int]$key.num -gt 65534 -or
            $key.tx -notmatch '^[1-9]\d{0,2}$' -or [int]$key.tx -gt 255) { throw 'Invalid meter identity' }
        $key.num
        $key.tx
    }
    if (@($keys.num | Sort-Object -Unique).Count -ne $keys.Count) { throw 'Ambiguous device numbers' }
}
$serial=(Get-Content "$root\.local\board.local.json" -Raw | ConvertFrom-Json).usb_serial
if ($serial -notmatch '^[A-F0-9]{16}$') { throw 'Invalid board ID' }
function Find-RadarLoader {
    $disks=@(Get-CimInstance Win32_DiskDrive -Filter "InterfaceType='USB'" | Where-Object {
        $_.PNPDeviceID -match "VEN_ADAFRUIT&PROD_NRF_UF2.*&${serial}&0$"
    })
    if ($disks.Count -ne 1) { return }
    $part=@(Get-CimAssociatedInstance -InputObject $disks[0] -Association Win32_DiskDriveToDiskPartition)
    if ($part.Count -ne 1) { return }
    $vol=@(Get-CimAssociatedInstance -InputObject $part[0] -Association Win32_LogicalDiskToPartition)
    if ($vol.Count -ne 1 -or $vol[0].VolumeName -ne 'NICENANO') { return }
    $info=Get-Content -LiteralPath ($vol[0].DeviceID+'\INFO_UF2.TXT') -Raw -ErrorAction SilentlyContinue
    if ($info -match 'Board-ID: nRF52840-nicenano\s') { return $vol[0].DeviceID }
}
if ($EnterUF2) {
    $drive=Find-RadarLoader
    if ($drive) { "Already in UF2 mode: $drive NICENANO"; return }
}
$ports=@(Get-PnpDevice -PresentOnly -Class Ports | Where-Object {
    $_.InstanceId -like 'USB\VID_2FE3&PID_0004&MI_00\*' -and
    (Get-PnpDeviceProperty -InstanceId $_.InstanceId -KeyName DEVPKEY_Device_Parent).Data -eq "USB\VID_2FE3&PID_0004\$serial"
})
if ($ports.Count -ne 1 -or $ports[0].FriendlyName -notmatch '\((COM\d+)\)') { throw 'No unique application port' }
$port=[IO.Ports.SerialPort]::new($Matches[1],115200)
$port.ReadTimeout=4000
$port.WriteTimeout=1000
$port.DtrEnable=$true
$previous=$null
try {
    $port.Open()
    for ($i=0; $i -lt $Samples; $i++) {
        do {
            $msg=$port.ReadLine().Trim()
        } while ($i -eq 0 -and $msg -match '^\*\*\* (Booting|Using) .*\*\*\*$')
        if ($msg -notmatch '^AR (M0\.2|M3|M4|M5) part=52840 id=([a-f0-9]{16}) vtor=00026000 seq=(\d+) ms=(\d+)(.*)$') { throw 'Unexpected device heartbeat' }
        $version=$Matches[1]
        $id=$Matches[2]
        $seq=[long]$Matches[3]
        $ms=[long]$Matches[4]
        $extra=$Matches[5]
        if ($M3 -and $version -ne 'M3') { throw 'M3 firmware expected' }
        if ($M4Command -and $version -ne 'M4') { throw 'M4 firmware expected' }
        if ($version -eq 'M5') {
            if ($extra -match '^ mode=M(?:8[123]|9[1234]) ') {
                $pattern='^( mode=M(?:8[123]|9[1234]) .+ bound=1 .+) extra=\d(?:/\d){11} auto=14'
                if ($extra.StartsWith(' mode=M82 ')) { $pattern+=' saved=[01] auth=[01]' }
                $roles='[P-]'
                if ($extra.StartsWith(' mode=M9')) {
                    $pattern+=' wait=\d+ freed=\d+ failures=\d+ ids=\d+(?:/\d+){13}'
                    if ($extra -match '^ mode=M9[234] ') { $pattern+=' badges=\d+(?:/\d+){13}' }
                    if ($extra -match '^ mode=M9[34] ') {
                        $pattern+=' avg=\d+/\d+/\d+ valid=\d+ events=\d+ top=\d+(?:/\d+){5}'
                    }
                    if ($extra.StartsWith(' mode=M94 ')) { $pattern+=' replaced=\d+' }
                    $roles='[OPLC-]'
                }
                foreach ($slot in 1..14) { $pattern+=" d$slot=$roles(?:,-?\d+){19}" }
                if ($extra -notmatch ($pattern+'$')) { throw 'Invalid fourteen-channel status' }
                $extra=$Matches[1]
            }
            if ($extra.StartsWith(' mode=M8 ')) {
                $pattern='^( mode=M8 .+ bound=1 .+) extra=\d/\d auto=4'
                foreach ($slot in 1..4) { $pattern+=" d$slot=[P-](?:,-?\d+){19}" }
                if ($extra -notmatch ($pattern+'$')) { throw 'Invalid M8 status' }
                $extra=$Matches[1]
            }
            if ($extra.StartsWith(' mode=M72 ')) {
                $suffix=if ($extra.Contains(' bound=1 ')) {
                    ' approved=([234]) d1=[ABCD-](?:,-?\d+){19} d2=[ABCD-](?:,-?\d+){19} d3=[ABCD-](?:,-?\d+){19} d4=[ABCD-](?:,-?\d+){19}$'
                } else { ' approved=(0)$' }
                if ($extra -notmatch ('^( mode=M72 .+) extra=\d/\d'+$suffix)) { throw 'Invalid M72 status' }
                $extra=$Matches[1]
                $approved=[int]$Matches[2]
            }
            if ($extra -match '^( mode=M7 [^\r\n]+) d1=[AB-](,-?\d+){19} d2=[AB-](,-?\d+){19}$') {
                $extra=$Matches[1]
            }
            if ($extra -notmatch '^ mode=(COEX|DEMO|LIVE|M7|M72|M8|M81|M82|M83|M91|M92|M93|M94) ant=\d+ state=\d+ ok=[01] ble=-?\d+ sid=[1-9]\d* bound=[01] link=[01] sub=[01] sent=\d+ err=\d+ ch=\d/\d counts=-?\d+/-?\d+/-?\d+$') { throw 'Invalid M5 status' }
        } elseif ($version -eq 'M4') {
            if ($extra -notmatch '^ ant=(\d+) state=(\d+) ok=([01]) sid=([1-9]\d*) bound=[01]( |$)') { throw 'Invalid M4 status' }
            if ($M4Command -and $Matches[3] -ne '1') { throw 'ANT scan not healthy' }
        } elseif ($version -eq 'M3') {
            if ($extra -notmatch '^ ble=(-?\d+) sid=([1-9]\d*) sub=[01] sent=\d+ err=\d+$') { throw 'Unexpected M3 status' }
            if (!$EnterUF2 -and $Matches[1] -ne '0') { throw 'BLE startup failed' }
        } elseif ($extra) { throw 'Unexpected M0 status' }
        if ($id -ne $serial) { throw 'Chip identity mismatch' }
        if ($null -ne $previous -and ($seq -ne $previous+1 -or $id -ne $lastId -or $ms -le $lastMs -or $ms-$lastMs -gt 1500)) { throw 'Discontinuous heartbeat' }
        $previous=$seq
        $lastMs=$ms
        $lastId=$id
        if ($M4Command -and $i -eq 0) { $port.WriteLine($M4Command) }
        if ($BindM5 -or $AllowM7) {
            $expected=if ($AllowM72) { 'M72' } elseif ($AllowM7) { 'M7' } else { 'LIVE' }
            $cmd=if ($AllowM7) { 'ALLOW ' } else { 'BIND ' }
            if ($version -ne 'M5' -or $extra -notmatch ("^ mode=$expected "+'ant=0 state=2 ok=1 ble=0 sid=([1-9]\d*) bound=([01]) ')) {
                throw "Healthy $expected firmware required"
            }
            if ($i -eq 0) {
                if ($Matches[2] -ne '0') { throw 'Already bound. Restart before rebinding.' }
                $bindSession=$Matches[1]
                $port.WriteLine($cmd+($ids -join ' '))
            } elseif ($Matches[1] -ne $bindSession -or $Matches[2] -ne '1' -or ($AllowM72 -and $approved -ne $keys.Count) -or ($BindM5 -and $extra -notmatch ' ch=[23]/[23] ')) {
                throw 'Meter configuration not confirmed'
            }
        }
        $msg
    }
    if ($EnterUF2) {
        $port.WriteLine('AR-M0-ENTER-UF2')
        try { $port.ReadLine().Trim() } catch { Write-Warning 'Checking USB after disconnect' }
    }
} finally { $port.Dispose() }
if ($EnterUF2) {
    $deadline=[DateTime]::UtcNow.AddSeconds(25)
    do {
        Start-Sleep -Milliseconds 500
        $drive=Find-RadarLoader
        if ($drive) { "Attack Radar UF2 verified: $drive NICENANO"; return }
    } while ([DateTime]::UtcNow -lt $deadline)
    throw 'Timed out waiting for the matching UF2 volume'
}
