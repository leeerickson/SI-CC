# Third-party software

SI Caption Studio is released under the GNU General Public License v3 (see LICENSE).
The downloads from the Releases page contain these components:

| Component | License | Source |
|---|---|---|
| FFmpeg (gyan.dev "full" build, includes whisper.cpp) | GPL v3 | https://ffmpeg.org · build and exact sources: https://www.gyan.dev/ffmpeg/builds/ · https://github.com/GyanD/codexffmpeg |
| Qt 6 / PySide6 | LGPL v3 | https://code.qt.io · https://pypi.org/project/PySide6/ |
| Python | PSF License | https://www.python.org |
| Bai Jamjuree font | SIL Open Font License 1.1 | https://fonts.google.com/specimen/Bai+Jamjuree |

Not included, downloaded by the app on request:

| Component | License | Source |
|---|---|---|
| Whisper models (ggml) | MIT | https://huggingface.co/ggerganov/whisper.cpp |
| Silero VAD model (ggml) | MIT | https://huggingface.co/ggml-org/whisper-vad |

## Translation (Pro)

| Component | License | Source |
|---|---|---|
| CTranslate2 (bundled) | MIT | https://github.com/OpenNMT/CTranslate2 |
| SentencePiece (bundled) | Apache 2.0 | https://github.com/google/sentencepiece |
| NumPy (bundled) | BSD 3-Clause | https://numpy.org |
| MADLAD-400 3B translation model (downloaded on request) | Apache 2.0 | https://huggingface.co/Nextcloud-AI/madlad400-3b-mt-ct2-int8 |
| M2M-100 translation models (downloaded on request) | MIT | https://huggingface.co/jncraton/m2m100_1.2B-ct2-int8 |

## Graphics card library (optional, not included)

On a computer with an NVIDIA graphics card the app can download **NVIDIA cuBLAS** so translation runs on
the card. It is not part of this program or its downloads: it is fetched, when you agree to it, from NVIDIA's
own `nvidia-cublas-cu12` package on PyPI and kept in the app's data folder. It is NVIDIA's proprietary
software, covered by the NVIDIA CUDA Toolkit licence: https://docs.nvidia.com/cuda/eula/
