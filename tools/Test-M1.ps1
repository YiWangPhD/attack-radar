$ErrorActionPreference = 'Stop'
Push-Location (Split-Path $PSScriptRoot -Parent)
try {
    $python = (Get-Command python3.11.exe -ErrorAction Stop).Source
    & $python -X utf8 -m unittest discover -s tests -v
    if ($LASTEXITCODE) { throw 'M1 tests failed' }
    $output = Join-Path 'build' ('replay-' + [guid]::NewGuid().ToString('N').Substring(0,8))
    New-Item -ItemType Directory -Path $output | Out-Null
    foreach ($n in 0,1,2,20) {
        $trace = Join-Path $output "$n.jsonl"
        & $python -X utf8 -m radar.replay --sources $n --lang en --jsonl $trace | Out-Null
        if ($LASTEXITCODE) { throw "Export failed for $n" }
        & $python -X utf8 -m radar.replay --read $trace --lang en | Select-Object -Last 1
        if ($LASTEXITCODE) { throw "Replay mismatch for $n" }
        Write-Output "Verified $trace"
    }
    & $python -X utf8 -m radar.replay --viewer (Join-Path $output 'M1.html')
    if ($LASTEXITCODE) { throw 'HTML generation failed' }
    Write-Output "Viewer $output\M1.html"
} finally { Pop-Location }
