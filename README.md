# SI Caption Studio

Caption video on your own PC. SI Caption Studio transcribes with Whisper (through FFmpeg),
lets you fix the text and timing, and writes caption files or a captioned video, including
real CEA-608/708 closed captions embedded in the video stream.

![SI Caption Studio](screenshot.png)

## Download

Get the latest version from the [Releases page](https://github.com/leeerickson/SI-Caption-Studio/releases/latest):

| File | Use it when |
|---|---|
| `SI-Caption-Studio-x.y.z-Setup.exe` | You want it installed with Start menu and desktop shortcuts. Installs for the current user, no administrator prompt. |
| `SI-Caption-Studio-x.y.z-Portable.zip` | You want one exe to run from any folder or a USB drive. Nothing is installed. |

Windows 10/11, 64-bit. FFmpeg is built in. The Whisper model is not: open **Settings** and
download one (Large v3 is the most accurate; an NVIDIA GPU makes it much faster).

The downloads are not code-signed yet, so Windows SmartScreen may warn on first run
("More info" > "Run anyway").

## Updating

The app looks for a new version when it starts and shows an **Update** button in the header.
**Settings > Check for updates** does the same on request, then downloads the new version
and restarts. Settings also updates FFmpeg and downloads Whisper models.

## What it does

- **Transcribe** any video or audio file FFmpeg can read, with language choice and optional
  voice-activity detection for tighter timing.
- **Format** captions for broadcast: characters per line, lines per caption, minimum and
  maximum duration, upper case, music-only removal.
- **Edit** text and timing against a video preview.
- **Export caption files**: SRT, WebVTT, SCC, MCC, TTML, ASS, SBV, plain text.
- **Make a captioned video**:
  - embedded **CEA-608 / CEA-708** captions (A/53 SEI in H.264 or HEVC), with or without re-encoding
  - a soft subtitle track
  - burned-in captions

## Run from source

```
pip install PySide6
python "SI Caption Studio.pyw"
```

An FFmpeg build with the `whisper` filter is needed (FFmpeg 8 or newer, "full" build from
gyan.dev); Settings can download it.

## Build a release

Needs Python 3.12, `pip install PySide6 pyinstaller pillow`, and Inno Setup 6
(`winget install JRSoftware.InnoSetup`).

1. Raise `__version__` in `caption_studio/__init__.py`, commit and push.
2. `powershell -ExecutionPolicy Bypass -File build\release.ps1 -Publish -Notes "What changed"`

That builds the installer and the portable zip into `dist\` and publishes them as release
`v<version>`. Every copy of the app then offers the update.

## License

GPL v3. See [LICENSE](LICENSE) and [THIRD-PARTY.md](THIRD-PARTY.md).
