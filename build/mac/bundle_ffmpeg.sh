#!/usr/bin/env bash
# macOS: copies Homebrew's ffmpeg-full (which has the Whisper filter) into a self-contained folder:
#   <out>/ffmpeg           the program
#   <out>/libs/*.dylib     every library it needs, rewritten to load from @executable_path/libs
#   <out>/libggml-*.so     Whisper's compute back ends (CPU, Metal, BLAS), which ggml loads at run time
#                          from the folder the program is in
#   build/mac/bundle_ffmpeg.sh <out dir>        (needs: brew install ffmpeg-full dylibbundler)
set -euo pipefail
OUT=$1
FF="$(brew --prefix ffmpeg-full)/bin/ffmpeg"
[ -x "$FF" ] || { echo "ffmpeg-full not installed"; exit 1; }
rm -rf "$OUT"; mkdir -p "$OUT/libs"
cp "$FF" "$OUT/ffmpeg"; chmod u+w "$OUT/ffmpeg"
# ggml back ends: Homebrew keeps them in ggml's libexec folder
GGML="$(brew --prefix ggml)"
backends=$(find "$GGML/libexec" "$GGML/lib" -maxdepth 1 -name "libggml-*.so" 2>/dev/null || true)
[ -n "$backends" ] || { echo "no ggml back ends found under $GGML"; exit 1; }
for b in $backends; do cp "$b" "$OUT/"; chmod u+w "$OUT/$(basename "$b")"; done
ls "$OUT"
# rewrite the program and the back ends to use only the libraries in libs/
fix=(-x "$OUT/ffmpeg")
for b in "$OUT"/libggml-*.so; do fix+=(-x "$b"); done
dylibbundler -of -b "${fix[@]}" -d "$OUT/libs" -p @executable_path/libs/ -s "$(brew --prefix)/lib" -s "$GGML/lib" </dev/null >/dev/null
# nothing may still point into Homebrew
bad=0
for f in "$OUT/ffmpeg" "$OUT"/libggml-*.so "$OUT"/libs/*.dylib; do
  if otool -L "$f" | tail -n +2 | grep -E "/opt/homebrew|/usr/local/(opt|Cellar|lib)"; then echo "  ^ in $f"; bad=1; fi
done
[ $bad = 0 ] || { echo "some libraries still load from Homebrew"; exit 1; }
# ggml first looks for its back ends in the folder Homebrew built it for (…/Cellar/ggml/<v>/libexec). On a Mac
# that has Homebrew's ggml, that would load Homebrew's back ends next to our libggml-base: two copies, and a crash.
# Point that built-in folder somewhere that never exists, so ggml uses the back ends beside our ffmpeg.
python3 - "$OUT"/libs/libggml*.dylib <<'PY'
import re, sys
for path in sys.argv[1:]:
    data = open(path, "rb").read()
    new, n = re.subn(rb"(/opt/homebrew|/usr/local/opt|/usr/local/Cellar)(/[^\x00]*?ggml[^\x00]*?libexec)",
                     lambda m: b"/" + b"x" * (len(m.group(1)) - 1) + m.group(2), data)
    if n:
        open(path, "wb").write(new)
        print(f"{path}: pointed {n} built-in back-end folder(s) away from Homebrew")
PY
if strings "$OUT"/libs/libggml*.dylib | grep -E "^/(opt/homebrew|usr/local).*ggml.*libexec"; then
  echo "a Homebrew back-end folder is still built into ggml"; exit 1
fi
# dylibbundler's edits break the old signatures: re-sign ad hoc so the files run (the release signing replaces this)
for f in "$OUT/ffmpeg" "$OUT"/libggml-*.so "$OUT"/libs/*.dylib; do codesign --force -s - "$f"; done
echo "$(ls "$OUT/libs" | wc -l | tr -d ' ') libraries, $(du -sh "$OUT" | cut -f1) in all"
