param([switch]$Simulate)
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
$settings = Get-Content "$root\.vscode\settings.json" -Raw | ConvertFrom-Json
$sdk = (Get-Content "$env:APPDATA\Garmin\ConnectIQ\current-sdk.cfg" -Raw).Trim()
$key = $settings.'monkeyC.developerKeyPath'
$java = $settings.'monkeyC.javaPath'
$sample = Join-Path $sdk 'samples\SimpleDataField'
$out = Join-Path $root 'build\ciq-smoke'
$prg = Join-Path $out 'SimpleDataField.prg'
$oldPath = $env:Path
try {
    $env:Path = "$java\bin;$sdk\bin;$oldPath"
    New-Item -ItemType Directory -Path $out -Force | Out-Null
    Copy-Item "$sample\source","$sample\resources","$sample\monkey.jungle" -Destination $out -Recurse -Force
    # Only change the product list in the disposable copy.
    [xml]$manifest = Get-Content "$sample\manifest.xml" -Raw
    $products = $manifest.manifest.application.products
    $products.RemoveAll()
    $device = $manifest.CreateElement('iq','product',$products.NamespaceURI)
    $device.SetAttribute('id','edge840')
    [void]$products.AppendChild($device)
    $manifest.Save("$out\manifest.xml")
    & "$sdk\bin\monkeyc.bat" -d edge840 -f "$out\monkey.jungle" -y $key -o $prg
    if ($LASTEXITCODE -ne 0 -or !(Test-Path $prg)) { throw 'Edge 840 build failed' }
    if ($Simulate) {
        $exe = Join-Path $sdk 'bin\simulator.exe'
        function Get-CiqSimulator {
            Get-Process -Name simulator -ErrorAction SilentlyContinue |
                Where-Object { $_.Path -eq $exe }
        }
        if (!(Get-CiqSimulator)) { Start-Process -FilePath $exe }
        $deadline = [DateTime]::UtcNow.AddSeconds(30)
        while (!(Get-CiqSimulator | Where-Object { $_.MainWindowHandle -ne 0 })) {
            if ([DateTime]::UtcNow -ge $deadline) { throw 'Simulator window timeout' }
            Start-Sleep -Milliseconds 300
        }
        & "$sdk\bin\monkeydo.bat" $prg edge840
        if ($LASTEXITCODE -ne 0) { throw 'Simulator load failed' }
    }
} finally {
    $env:Path = $oldPath
}
