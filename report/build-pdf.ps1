# build-pdf.ps1 - report.md -> report.pdf without LaTeX: pandoc makes one self-contained HTML
# page, Edge prints it. Run from anywhere:  powershell -File report\build-pdf.ps1
$ErrorActionPreference = 'Stop'
$here = $PSScriptRoot
$tmp = Join-Path $env:TEMP 'kel5-report'
$pandoc = (Get-Command pandoc -ErrorAction SilentlyContinue).Source
if (-not $pandoc) { $pandoc = "$env:LOCALAPPDATA\Pandoc\pandoc.exe" }   # installed, but this shell predates it
New-Item -ItemType Directory -Force $tmp | Out-Null
Push-Location $here
try {
    & $pandoc report.md -s --embed-resources --css report.css --resource-path=. -o "$tmp\report.html"
} finally { Pop-Location }
$edge = "${env:ProgramFiles(x86)}\Microsoft\Edge\Application\msedge.exe"
$out = Join-Path (Split-Path $here) 'report.pdf'
Start-Process -FilePath $edge -Wait -ArgumentList @('--headless', '--disable-gpu', '--no-pdf-header-footer',
    "--user-data-dir=$tmp\edge", "--print-to-pdf=`"$out`"", "file:///$($tmp -replace '\\','/')/report.html")
Write-Host "wrote $out"
