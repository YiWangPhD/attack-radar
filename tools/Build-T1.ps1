$ErrorActionPreference = 'Stop'
Push-Location (Split-Path $PSScriptRoot)
try {
    $env:UV_CACHE_DIR = "$PWD\.uv-cache"
    $env:PYINSTALLER_CONFIG_DIR = "$PWD\build\t1-cache"
    uv run --with pyserial==3.5 --with pyinstaller==6.22.3 python -m PyInstaller --clean --noconfirm --onedir --console --hide-console hide-early --name installer --distpath build/t1 --specpath build/t1-spec --workpath build/t1-work tools/installer.py
    if ($LASTEXITCODE) { throw 'T1 build failed' }
    Compress-Archive -Path build/t1/installer -DestinationPath build/t1/BoardFlasher.zip -Force
} finally {
    Pop-Location
}
