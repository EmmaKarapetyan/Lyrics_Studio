# Armenian Song mode (local prototype)

Use Song mode when you have a recording and need an editable first draft. Open the **local companion URL**, choose the original media, leave Lyrics empty and click **Armenian Song mode · Create draft**. Armenian is the editor's fixed recognition language. You can cancel during processing. The draft goes into **Lyrics** with Whisper's original spelling and line breaks. Review it, then click **Time with AI** yourself if you want timed captions.

## Run on Windows

The [hosted QA editor](https://emmakarapetyan.github.io/Lyrics_Studio/preview/qa-v2/) can use the worker on the same desktop. Add `--qa-preview` to the server command below. This enables requests from the project's GitHub Pages origin on loopback port 8766. Open the QA editor, choose a song, leave Lyrics empty and click **Armenian Song mode · Create draft**. Allow local network access if your browser asks. The song is processed on your desktop. Other testers need a running companion on their own computer.

From the repository root, with 64-bit Python 3.11 or later (3.11 tested):

```powershell
$song = Join-Path $env:LOCALAPPDATA 'LyricsStudioSong'
New-Item -ItemType Directory -Force $song | Out-Null
py -3.11 -m venv "$song/venv"
& "$song/venv/Scripts/python.exe" -m pip install -r companion/requirements.txt
curl.exe -fL --retry 2 'https://github.com/TRvlvr/model_repo/releases/download/all_public_uvr_models/UVR-MDX-NET-Voc_FT.onnx' -o "$song/UVR-MDX-NET-Voc_FT.onnx"
curl.exe -fL --retry 2 'https://huggingface.co/Vana-Labs/stt-whisper/resolve/3f081b4446f20d1670d3e013bb7075c6ae1b69b8/ggml-large-v3-turbo-hy.bin' -o "$song/ggml-large-v3-turbo-hy.bin"
curl.exe -fL 'https://github.com/ggml-org/whisper.cpp/releases/download/v1.8.2/whisper-bin-x64.zip' -o "$song/whisper.zip"
Expand-Archive "$song/whisper.zip" -DestinationPath "$song/whisper" -Force
& "$song/venv/Scripts/python.exe" companion/serve.py --models "$song" --cli "$song/whisper/Release/whisper-cli.exe"
```

Open **http://127.0.0.1:8765/** in Chrome. On subsequent runs only start the server. On other platforms supply a native whisper.cpp CLI with `--cli`. The browser uploads the original file to this loopback server. A per-job temporary directory holds the decoded audio, isolated stem, and draft and is removed when the job ends. Close the companion after use. Model files stay on disk.

### Windows CPUs where the release CLI fails to start

Run `whisper-cli.exe --help` before starting a long job. On the test desktop the published x64 executable exited with Windows status `0xC000001D` (illegal instruction). With a MinGW-w64 C++ toolchain, CMake and Ninja on PATH, build the same release locally:

```powershell
git clone --depth 1 --branch v1.8.2 https://github.com/ggml-org/whisper.cpp "$song/whisper-src"
cmake -S "$song/whisper-src" -B "$song/cpu" -G Ninja -DCMAKE_BUILD_TYPE=Release -DGGML_NATIVE=OFF -DGGML_AVX=OFF -DGGML_AVX2=OFF -DGGML_FMA=OFF -DGGML_F16C=OFF -DGGML_BMI2=OFF -DGGML_SSE42=OFF -DWHISPER_BUILD_TESTS=OFF -DBUILD_SHARED_LIBS=OFF
cmake --build "$song/cpu" --target whisper-cli -j 3
& "$song/venv/Scripts/python.exe" companion/serve.py --models "$song" --cli "$song/cpu/bin/whisper-cli.exe"
```

The desktop song benchmark also used an **OpenBLAS 0.3.34** build of this same CLI. In an MSYS2 UCRT64 installation with the matching C++ toolchain, install the [UCRT64 OpenBLAS package](https://packages.msys2.org/packages/mingw-w64-ucrt-x86_64-openblas). The tested package was `0.3.34-1`, SHA-256 `d9e14c9440d9aa70b6d09cdf0b8117995d181ced9c3d233ad7b62a907982add5`. With UCRT64's `bin` on PATH and the CPU configuration above, add:

```powershell
cmake -S "$song/whisper-src" -B "$song/cpu" -DGGML_BLAS=ON -DGGML_BLAS_VENDOR=OpenBLAS -DCMAKE_PREFIX_PATH=C:/msys64/ucrt64 -DBLAS_INCLUDE_DIRS=C:/msys64/ucrt64/include/openblas
cmake --build "$song/cpu" --target whisper-cli -j 2
$env:OPENBLAS_NUM_THREADS = '2'
& "$song/venv/Scripts/python.exe" companion/serve.py --models "$song" --cli "$song/cpu/bin/whisper-cli.exe"
```

## Pipeline

1. Decode the first audio stream to stereo 44.1 kHz with the FFmpeg binary included in imageio-ffmpeg.
2. Run **UVR-MDX-NET-Voc_FT.onnx** on CPU with ONNX Runtime. For this model, the primary stem is Vocals, FFT size 7680, hop 1024, 3072 frequency bins, 256 frames and compensation 1.021. Each 261,120-sample stereo tile is zero-padded by 3,840 samples on each side for the STFT. The worker trims 3,840 samples from each reconstructed tile edge and advances by 253,440 samples. [UVR model metadata](https://github.com/Anjok07/ultimatevocalremovergui/blob/master/models/MDX_Net_Models/model_data/model_data.json)
3. Keep the mono 44.1 kHz vocal stem in Float32. FFmpeg resamples it to 16 kHz and converts it to signed 16-bit PCM once. Run **whisper.cpp v1.8.2** with `-l hy -otxt` and up to four CPU threads and the exact **ggml-large-v3-turbo-hy.bin** (1,624,555,275 bytes). The worker verifies its SHA-256 before inference. [Vana-Labs checkpoint](https://huggingface.co/Vana-Labs/stt-whisper/tree/3f081b4446f20d1670d3e013bb7075c6ae1b69b8)

To run the same pipeline directly and retain the stem, raw draft and stage timings, give it a **new work directory**:

```powershell
& "$song/venv/Scripts/python.exe" companion/pipeline.py recording.mp4 ./song-run "$song" "$song/whisper/Release/whisper-cli.exe"
```

The browser's existing empty-lyrics recognizer is **Meta Omnilingual ASR CTC 300M v2**. **Meta MMS** is the supplied-lyrics aligner. For a dictionary-off comparison on the identical vocal samples, run `tests/song_compare.py --help` for the operands. It uses the branch's pinned Meta ONNX weights, Armenian token filter and greedy CTC decoding and writes both raw outputs and timings next to each vocal WAV. Whisper's CLI timing includes model load; Meta's session initialization is excluded.

## Repeat the checks in this checkout

The [desktop test results](TESTING.md) include raw drafts, stage timings and the limits of the comparison.

These commands use the cached models, CPU build and ChromeDriver under `tests/.artifacts`. The browser test needs Selenium, desktop Chrome and its matching ChromeDriver. Add `--preflight` to run only the visibility, error and cancellation checks. The full run also creates a real draft, plays the original and explicitly invokes Time with AI, which uses the editor's existing model downloads.

```powershell
$a = 'tests/.artifacts'
$python = "$a/song-env/Scripts/python.exe"
$cli = "$a/song-fast-bin/whisper-cli.exe"
& $python companion/serve.py --models $a --cli $cli
```

In a separate PowerShell window from the repository root, set the same three variables and run:

```powershell
& $python tests/test_song_browser.py --driver "$a/driver/chromedriver-win64/chromedriver.exe" --models $a --cli $cli --clip "$a/song-speech/clip.wav"
& $python tests/song_compare.py --meta "$a/song-meta.onnx" --tokens "$a/omni-tokens.txt" --whisper "$a/ggml-large-v3-turbo-hy.bin" --cli $cli "$a/song-alo/vocals16.wav" "$a/song-azat/vocals16.wav" "$a/song-speech/vocals16.wav"
```
