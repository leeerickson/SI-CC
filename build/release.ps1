# Builds a release of SI Caption Studio:
#   SI-Caption-Studio-<version>-Setup.exe      installer (per user, no admin prompt)
#   SI-Caption-Studio-<version>-Portable.zip   single exe, nothing to install
# The version comes from caption_studio\__init__.py. FFmpeg is embedded in both;
# Whisper models are not (the app downloads them from Settings).
#
#   powershell -ExecutionPolicy Bypass -File build\release.ps1
#   powershell -ExecutionPolicy Bypass -File build\release.ps1 -Publish
#
# -Publish  pushes the tag v<version> and creates the GitHub release with both
#           files (needs the GitHub CLI signed in: gh auth login). Running copies
#           of the app find it with "Check for updates".
# -Notes    release notes text for -Publish
# -Stage    build    only the programs (PyInstaller), into <OutDir>\stage, so they can be signed
#           package  only the zip and installer, from <OutDir>\stage (after signing)
#           all      both (the default)
#   The GitHub Actions build (.github/workflows/build.yml) runs build, signs, then package.
param(
    [string]$OutDir = "",
    [string]$Ffmpeg = "",
    [switch]$Publish,
    [string]$Notes = "",
    [ValidateSet("all", "build", "package")]
    [string]$Stage = "all"
)
$ErrorActionPreference = "Stop"
$src  = Split-Path -Parent $PSScriptRoot
$py   = "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe"
if (-not (Test-Path $py)) { $py = (Get-Command python -ErrorAction Stop).Source }
$work = Join-Path $env:TEMP "sicaption_release"
$name = "SI Caption Studio"

$version = (Select-String -Path "$src\caption_studio\__init__.py" -Pattern '__version__\s*=\s*"([^"]+)"').Matches[0].Groups[1].Value
if (-not $OutDir) { $OutDir = Join-Path $src "dist" }
$stageDir = Join-Path $OutDir "stage"
$portable = Join-Path $stageDir "portable"
$onedir   = Join-Path $stageDir "onedir"
$ico      = Join-Path $stageDir "app.ico"
$doBuild   = $Stage -ne "package"
$doPackage = $Stage -ne "build"
if ($doBuild -and -not $Ffmpeg) {
    $Ffmpeg = @("$env:LOCALAPPDATA\SI Caption Studio\ffmpeg\ffmpeg.exe", "F:\FFMPEG Tools\ffmpeg.exe") |
        Where-Object { Test-Path $_ } | Select-Object -First 1
}
if ($doBuild -and (-not $Ffmpeg -or -not (Test-Path $Ffmpeg))) { throw "ffmpeg.exe not found; pass -Ffmpeg <path> (it needs the Whisper filter)" }
$iscc = @("$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe", "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe") |
    Where-Object { Test-Path $_ } | Select-Object -First 1
if ($doPackage -and -not $iscc) { throw "Inno Setup 6 not found. Install it with: winget install JRSoftware.InnoSetup" }

Write-Host "SI Caption Studio $version  (stage: $Stage, ffmpeg: $Ffmpeg)"
New-Item -ItemType Directory -Force $OutDir | Out-Null
if ($doBuild) {
if (Test-Path $work) { Remove-Item $work -Recurse -Force }
if (Test-Path $stageDir) { Remove-Item $stageDir -Recurse -Force }
New-Item -ItemType Directory -Force $work, $stageDir | Out-Null
& $py (Join-Path $PSScriptRoot "make_icon.py") $ico
$splash = Join-Path $work "splash.png"
& $py (Join-Path $PSScriptRoot "make_splash.py") $splash
if ($LASTEXITCODE -ne 0) { throw "icon generation failed" }
# sentencepiece wheels repaired with delvewheel carry their DLLs in sentencepiece.libs
$spLibs = Join-Path (Split-Path $py) "Lib\site-packages\sentencepiece.libs"
$spArgs = @()
if (Test-Path $spLibs) { $spArgs = @("--add-binary", "$spLibs\*.dll;sentencepiece.libs") }

function Invoke-Build([string]$mode, [string]$dist) {
    & $py -m PyInstaller --noconfirm --clean $mode --windowed --name $name --icon $ico --splash $splash `
        --distpath $dist --workpath "$work\w$mode" --specpath "$work\w$mode" --log-level WARN `
        --paths $src --add-data "$src\fonts;fonts" --add-data "$src\icons;icons" --add-binary "$Ffmpeg;." `
        --exclude-module tkinter --exclude-module scipy --exclude-module matplotlib `
        --exclude-module PIL --exclude-module cv2 --collect-all ctranslate2 --hidden-import sentencepiece `
        @spArgs (Join-Path $src "SI Caption Studio.pyw")
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller $mode failed" }
}

Write-Host "Building the portable exe..."
Invoke-Build "--onefile" $portable
Write-Host "Building the installer's program folder..."
Invoke-Build "--onedir" $onedir
}

if (-not $doPackage) {
    Write-Host "Built into $stageDir (sign the exe files there, then run with -Stage package)"
    exit 0
}

# ---- portable: one exe in a zip
Copy-Item "$src\LICENSE" "$portable\LICENSE.txt"
Copy-Item "$src\THIRD-PARTY.md" $portable
Set-Content "$portable\READ ME.txt" -Encoding utf8 -Value @"
SI Caption Studio $version - portable

Run "SI Caption Studio.exe" from any folder you can write to. Nothing is installed.
FFmpeg is built in. Whisper models are downloaded from Settings (or put a
ggml-*.bin file beside the exe). Downloads and settings are kept in
%LOCALAPPDATA%\SI Caption Studio.

Updates: Settings > Check for updates.
https://github.com/leeerickson/SI-CC
"@
$zip = Join-Path $OutDir "SI-Caption-Studio-$version-Portable.zip"
if (Test-Path $zip) { Remove-Item $zip }
Compress-Archive -Path "$portable\*" -DestinationPath $zip -CompressionLevel Fastest

# ---- installer: folder build (starts faster than the single exe)
Write-Host "Building the installer..."
& $iscc /Qp "/DAppVersion=$version" "/DSourceDir=$onedir\$name" "/DSourceRoot=$src" "/DOutDir=$OutDir" "/DIconFile=$ico" `
    (Join-Path $PSScriptRoot "installer.iss")
if ($LASTEXITCODE -ne 0) { throw "Inno Setup failed" }
$setup = Join-Path $OutDir "SI-Caption-Studio-$version-Setup.exe"

Get-Item $setup, $zip | ForEach-Object { "{0,-48} {1,6:N0} MB" -f $_.Name, ($_.Length / 1MB) }

if ($Publish) {
    $gh = (Get-Command gh -ErrorAction SilentlyContinue).Source
    if (-not $gh) { $gh = "$env:ProgramFiles\GitHub CLI\gh.exe" }
    if (-not $Notes) { $Notes = "SI Caption Studio $version" }
    Write-Host "Publishing v$version..."
    & $gh release create "v$version" $setup $zip --repo leeerickson/SI-CC --title "SI Caption Studio $version" --notes $Notes
    if ($LASTEXITCODE -ne 0) { throw "gh release create failed (signed in? run: gh auth login)" }
}
