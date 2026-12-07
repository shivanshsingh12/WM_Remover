$ErrorActionPreference = "Stop"

Write-Host "1. Building frontend production bundle..."
$env:PATH = "C:\Program Files\nodejs;" + $env:PATH
Push-Location frontend
npm.cmd run build
Pop-Location

Write-Host "2. Building standalone Windows app with PyInstaller..."
.venv\Scripts\python.exe -m PyInstaller --noconfirm --clean pdf_zowis.spec

Write-Host "3. Creating distributable ZIP archive..."
$zipPath = "dist\PDF-ZOWIS-Windows-x64.zip"
if (Test-Path $zipPath) { Remove-Item $zipPath -Force }
.venv\Scripts\python.exe -c "import shutil; shutil.make_archive('dist/PDF-ZOWIS-Windows-x64', 'zip', 'dist', 'PDF-ZOWIS')"

Write-Host "Done! Standalone folder: dist\PDF-ZOWIS\PDF-ZOWIS.exe"
Write-Host "Shareable ZIP: $zipPath"
