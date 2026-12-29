$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
function Invoke-CheckedPython {
    & python @args
    if ($LASTEXITCODE -ne 0) { throw "Python failed with exit code $LASTEXITCODE" }
}
Invoke-CheckedPython -m pip install "pyinstaller==6.16.0" "openpyxl==3.1.5" "defusedxml==0.7.1"
Invoke-CheckedPython -m unittest discover -s tests -v
Invoke-CheckedPython icon.py
Invoke-CheckedPython -m PyInstaller --clean --noconfirm --onefile --windowed --name HF-Download --icon build/hf.ico --add-data "build/hf.ico:build" --add-data "presets/ZONOS3-six.csv:presets" app.py
$program = Join-Path $PSScriptRoot 'dist/HF-Download.exe'
$process = Start-Process -FilePath $program -ArgumentList '--self-test' -PassThru
if (-not $process.WaitForExit(60000)) { $process.Kill(); throw 'GUI self-test timed out' }
if ($process.ExitCode -ne 0) { throw "GUI self-test failed with exit code $($process.ExitCode)" }
Get-FileHash -Algorithm SHA256 $program
