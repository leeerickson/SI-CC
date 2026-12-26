# Builds SI Caption Studio as a single .exe with ffmpeg embedded inside it.
# The Whisper model is NOT included: the app looks for ggml-*.bin next to the exe,
# in a "models" folder beside it, or wherever it was last chosen (the "..." button).
#
#   powershell -ExecutionPolicy Bypass -File build\build.ps1
#
# -OutDir   folder the exe is written to
# -Ffmpeg   ffmpeg.exe to embed (needs the Whisper filter)
param(
    [string]$OutDir = "F:\FFMPEG Tools",          # beside the ggml model, so it is found automatically
    [string]$Ffmpeg = "F:\FFMPEG Tools\ffmpeg.exe"
)
$ErrorActionPreference = "Stop"
$src  = Split-Path -Parent $PSScriptRoot
$py   = "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe"
$work = Join-Path $env:TEMP "sicaption_build"
$name = "SI Caption Studio"
if (-not (Test-Path $Ffmpeg)) { throw "ffmpeg not found: $Ffmpeg" }

New-Item -ItemType Directory -Force $work | Out-Null
$ico = Join-Path $work "app.ico"
& $py (Join-Path $PSScriptRoot "make_icon.py") $ico
$splash = Join-Path (Split-Path $ico) "splash.png"
& $py (Join-Path $PSScriptRoot "make_splash.py") $splash
if ($LASTEXITCODE -ne 0) { throw "icon generation failed" }

& $py -m PyInstaller --noconfirm --clean --onefile --windowed --name $name --icon $ico --splash $splash `
    --distpath $OutDir --workpath $work --specpath $work `
    --paths $src --add-data "$src\fonts;fonts" --add-data "$src\icons;icons" --add-binary "$Ffmpeg;." `
    --exclude-module tkinter --exclude-module scipy --exclude-module matplotlib `
    --exclude-module PIL --exclude-module cv2 --collect-all ctranslate2 --hidden-import sentencepiece `
        --add-binary "$(Split-Path $py)\Lib\site-packages\sentencepiece.libs\*.dll;sentencepiece.libs" `
    (Join-Path $src "SI Caption Studio.pyw")
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed" }

Write-Host "`nBuilt: $OutDir\$name.exe"
