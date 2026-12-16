# Builds the plugin and writes out\Gamut Recorder.zip for Decky's "Install plugin from ZIP".
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
npm run build
if ($LASTEXITCODE) { exit $LASTEXITCODE }
$out = Join-Path $PSScriptRoot 'out'
Remove-Item -Recurse -Force $out -ErrorAction SilentlyContinue
New-Item -ItemType Directory -Force $out | Out-Null
$zip = Join-Path $out 'Gamut Recorder.zip'
Add-Type -AssemblyName System.IO.Compression, System.IO.Compression.FileSystem
$files = 'plugin.json', 'package.json', 'main.py', 'LICENSE', 'README.md', 'dist/index.js', 'py_modules/gamut_recorder.py'
$archive = [System.IO.Compression.ZipFile]::Open($zip, 'Create')
try {
    # Entry names need '/': Compress-Archive on Windows PowerShell writes '\', which Linux keeps in file names.
    foreach ($f in $files) {
        [System.IO.Compression.ZipFileExtensions]::CreateEntryFromFile($archive, (Join-Path $PSScriptRoot $f), "Gamut Recorder/$f") | Out-Null
    }
} finally { $archive.Dispose() }
Write-Host "Wrote out\Gamut Recorder.zip"
