# SI Caption Studio

Caption video on your own PC. SI Caption Studio transcribes with Whisper (through FFmpeg),
lets you fix the text and timing, and writes caption files or a captioned video, including
real CEA-608/708 closed captions embedded in the video stream.

![SI Caption Studio](screenshot.png)

## Download

Get the latest version from the [Releases page](https://github.com/leeerickson/SI-CC/releases/latest):

| File | Use it when |
|---|---|
| `SI-Caption-Studio-x.y.z-Setup.exe` | You want it installed with Start menu and desktop shortcuts. Installs for the current user, no administrator prompt. |
| `SI-Caption-Studio-x.y.z-Portable.zip` | You want one exe to run from any folder or a USB drive. Nothing is installed. |

Windows 10/11, 64-bit. FFmpeg is built in. The Whisper model is not: open **Settings** and
download one (Large v3 is the most accurate; an NVIDIA GPU makes it much faster).

The downloads are not code-signed yet, so Windows SmartScreen may warn on first run
("More info" > "Run anyway").

**Mac (Apple Silicon, macOS 13 or newer):** download `SI-Caption-Studio-x.y.z-mac-Apple-Silicon.dmg`,
open it and drag the app to Applications. FFmpeg with Whisper is built in, and Whisper runs on the Mac's
GPU (Metal). Download a model in **Settings** as on Windows. The video encoders are Apple VideoToolbox
(hardware) and x264/x265. Until the Mac build is notarized, right-click the app and choose **Open** the
first time. On a Mac, new versions are downloaded from the release page (the app opens it for you), and
FFmpeg updates with the app.

## Updating

The app looks for a new version when it starts and shows an **Update** button in the header.
**Settings > Check for updates** does the same on request, then downloads the new version
and restarts. Settings also updates FFmpeg and downloads Whisper models.

## Trial and registration

> **Test builds (1.6.0 and later):** registration is switched off while the app is being tested. There is no
> trial clock and every feature is unlocked. The rest of this section describes how it works when
> registration is switched back on (`ENABLED` in `caption_studio/licensing.py`).

The app runs as a full 30-day trial. After that it needs a registration code, which is tied to your email
address (not to one computer) and works offline. Get one from the
[registration page](https://streamingidiot.com/register-your-software/), then use **Register** in the header.

There are two editions. **Standard** has everything for captioning one file at a time. **Pro** adds the
batch queue and watch folder, the command line, and translation into other languages. The trial runs
as Pro.

## What it does

- **Transcribe** any video or audio file FFmpeg can read. Word-level timing starts each
  caption when its first word is spoken. Optional voice-activity detection, and
  translation of other languages to English.
- **Translate captions** into 40+ languages on your own computer (Pro). Nothing is sent to the
  internet; a translation model (0.5 to 2.8 GB) is downloaded once. Timing is kept, sentences are
  translated whole, and the result can be undone. Machine translation needs a human check.
- **Word list**: names and terms Whisper gets wrong, corrected automatically after every
  transcription (`what Whisper writes => what it should be`).
- **Format** captions for broadcast: characters per line, lines per caption, minimum and
  maximum duration, upper case, music-only removal, pop-on or roll-up, top or bottom
  (also per caption, to keep one off a lower-third graphic).
- **Edit** text and timing against a video preview and a waveform timeline: drag a caption
  to move it, drag its edge to retime it. Find and replace across all captions.
  Undo and redo (Ctrl+Z / Ctrl+Y) for every change.
- **Speaker marks**: Ctrl+G puts `>>` in front of a caption for a change of speaker;
  Ctrl+Shift+G adds a name (`>> ANNA: ...`).
- **Check** captions against delivery rules: reading rate, line length, time on screen,
  overlaps, gaps, characters CEA-608 cannot show. **Fix all** re-wraps or splits captions
  that are too wide, trims overlaps, and stretches or merges captions that are too short.
- **Export caption files**: SRT, WebVTT, SCC, MCC, TTML, ASS, SBV, plain text.
- **Make a captioned video**:
  - embedded **CEA-608 / CEA-708** captions (A/53 SEI in H.264 or HEVC), with or without re-encoding
  - a soft subtitle track
  - burned-in captions
- **A second language**: pick one (Spanish, French, or any of 40+) and every caption gets a
  translation beside it in the table, made on your computer, which you can correct before exporting
  and which is saved in the project. On export it goes out beside the first language:
  - **CC3** in CEA-608 and **service 2** in CEA-708, embedded in the video and in the MCC file
  - a second subtitle track tagged with the language
  - `name.es.srt`-style caption files, and `name.en-es.scc` with both languages as CC1 and CC2
  - burned in: the first language, the second, or both
  Languages in a script CEA-608 cannot show (Japanese, Russian, Arabic, ...) get everything except CC3.
- **Names stay as they are**: the Word list has a box for names and terms that must not be
  translated (dancers, the studio, song titles). Sound tags such as `[applause]` are translated.
- **Graphics card**: on a PC with an NVIDIA card the app offers to download NVIDIA's cuBLAS library
  (about 530 MB, once), which makes translation roughly ten times faster.
- **Batch queue**: drop in a folder and let it transcribe and export every file unattended.
  It can keep watching the folder and caption new files as they arrive.
- **Projects**: save a job (`.sicap`) and reopen it later; unsaved work is recovered after a crash.

## Command line

Any of the output options runs the job without opening the window:

```
"SI Caption Studio.exe" video.mp4 --srt --scc --embed
"SI Caption Studio.exe" D:\Recital --formats srt,vtt --outdir D:\Captions --skip-existing
"SI Caption Studio.exe" D:\Incoming --srt --embed --watch
"SI Caption Studio.exe" show.mp4 --srt --vtt --translate-to es,fr
"SI Caption Studio.exe" show.mp4 --srt --scc --embed --soft --second-language es
"SI Caption Studio.exe" show.mp4 --burn --second-language fr --burn-language both
"SI Caption Studio.exe" video.mp4 --captions fixed.srt --embed --rollup 3
"SI Caption Studio.exe" --help
```

Options that are not given use what was last set in the app (model, language, formatting,
word list). The exe is a windowed program, so a batch file has to wait for it explicitly,
and `--log` keeps the progress output:

```
start /wait "" "SI Caption Studio.exe" video.mp4 --srt --log captions.log
if errorlevel 1 echo Captioning failed
```

## Run from source

```
pip install PySide6
python "SI Caption Studio.pyw"
```

An FFmpeg build with the `whisper` filter is needed (FFmpeg 8 or newer, "full" build from
gyan.dev); Settings can download it.

## Build a release

The Mac app is built by the `mac` job in `.github/workflows/build.yml`: it bundles Homebrew's
`ffmpeg-full` (`build/mac/bundle_ffmpeg.sh`), checks Whisper transcribes a spoken test clip, builds the
app with PyInstaller, captions the clip with the built app's command line, then signs and packages it
(`build/mac/mac-package.sh`). With the `MAC_CERT_P12_BASE64`, `MAC_CERT_PASSWORD`, `APPLE_ID`,
`APPLE_APP_PASSWORD` and `APPLE_TEAM_ID` secrets (the same ones StreamScope uses) it is signed with the
Developer ID certificate and notarized; without them it's ad-hoc signed. Intel Macs aren't built: Homebrew
makes `ffmpeg-full` for Apple Silicon only.

### Windows

Needs Python 3.12, `pip install PySide6 pyinstaller pillow`, and Inno Setup 6
(`winget install JRSoftware.InnoSetup`).

1. Raise `__version__` in `caption_studio/__init__.py`, commit and push.
2. `powershell -ExecutionPolicy Bypass -File build\release.ps1 -Publish -Notes "What changed"`

That builds the installer and the portable zip into `dist\` and publishes them as release
`v<version>`. Every copy of the app then offers the update.

## License

GPL v3. See [LICENSE](LICENSE) and [THIRD-PARTY.md](THIRD-PARTY.md).
