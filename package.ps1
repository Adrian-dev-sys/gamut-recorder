# Builds the plugin and writes out\Gamut Recorder.zip for Decky's "Install plugin from ZIP".
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
npm run build
if ($LASTEXITCODE) { exit $LASTEXITCODE }
$stage = Join-Path $PSScriptRoot 'out\Gamut Recorder'
Remove-Item -Recurse -Force (Join-Path $PSScriptRoot 'out') -ErrorAction SilentlyContinue
New-Item -ItemType Directory -Force (Join-Path $stage 'dist'), (Join-Path $stage 'py_modules') | Out-Null
Copy-Item plugin.json, package.json, main.py, LICENSE, README.md $stage
Copy-Item dist\index.js (Join-Path $stage 'dist')
Copy-Item py_modules\gamut_recorder.py (Join-Path $stage 'py_modules')
Compress-Archive -Path $stage -DestinationPath (Join-Path $PSScriptRoot 'out\Gamut Recorder.zip')
Write-Host "Wrote out\Gamut Recorder.zip"
