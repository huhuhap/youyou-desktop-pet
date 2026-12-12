$ErrorActionPreference = 'Stop'
Push-Location $PSScriptRoot
$originalPath = $env:Path
try {
    # Keep unrelated Qt, ICU and TLS libraries out of the dependency search.
    $python = (Get-Command python -CommandType Application | Select-Object -First 1).Source
    $env:Path = "$(Split-Path $python);$env:SystemRoot\System32;$env:SystemRoot"
    & $python -m PyInstaller --clean --noconfirm --onefile --windowed --noupx `
        --name Youyou --icon youyou.ico --hidden-import win32timezone `
        --add-data "youyou.png:." --add-data "youyou-alert.png:." `
        --add-data "youyou.ico:." companion.pyw
    if ($LASTEXITCODE) { throw 'PyInstaller failed' }
    Get-FileHash -Algorithm SHA256 -LiteralPath dist/Youyou.exe
} finally {
    $env:Path = $originalPath
    Pop-Location
}
