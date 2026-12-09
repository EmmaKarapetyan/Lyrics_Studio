# Browser-only Armenian Song mode feasibility test

This static prototype runs the separator and recognizer in separate, cancellable Web Workers. Selecting a file does not send it anywhere. **Create draft** starts the downloads. Model weights are streamed into origin-private file storage and reused on subsequent attempts. The prototype keeps an existing draft on failure and writes a successful result into an editable text area. It is isolated from the public editor and its **Time with AI** implementation.

## What was tested

- **Audio preparation.** Web Audio decodes the media to 44.1 kHz. ONNX Runtime Web 1.22.0 runs the pinned UVR-MDX-NET-Voc_FT weights. The worker uses the verified 7,680-point FFT, 1,024-sample hop, 256 frames, independent zero-padded tiles, 3,840-sample trim and Float32 overlap-add. The browser resamples the mono vocal stem to 16 kHz before PCM16 quantization. Browser decoding and resampling have not been established as byte-identical to FFmpeg. The prototype accepts mono and stereo inputs.
- **Recognition.** The tested checkpoint is the same 1,624,555,275-byte Vana-Labs Armenian GGML file used by the companion. The official demo runtime is pinned by its SHA-256 in `stage.py`. Its `full_default` binding exposes Armenian, thread count and translation. It uses greedy sampling internally and does not expose the native app’s beam controls or the handoff’s no-temperature-fallback switch. No previous transcript is used as a prompt.
- **Model loading.** To avoid holding a second full model in JavaScript memory, the worker services Emscripten file reads with slices from the cached file. The test supplied UTF-8 JavaScript and cross-origin isolation. A standalone recognition probe on a previously verified vocal WAV downloaded the exact checkpoint from a local static mirror in about 43 seconds. The engine reported loading 1,623.92 MB of weights, allocated its attention caches and several compute buffers, then aborted at 84.43 seconds while attempting another **60.09 MB** allocation. The tested build's linear memory limit is 2,000 MiB. This measures the stock CPU/WASM build on one desktop. A custom higher-memory build or WebGPU backend would need its own compatibility and performance test.

### Clean-browser outcome

Chrome 158.0.8127.108 used a fresh profile and a developer-controlled static HTTPS origin with both companion ports (8765 and 8766) closed. There were no model requests on page load and no local-network permission was granted. Selecting a real MP3 and cancelling during model download returned the UI to its ready state. An injected HTTP 503 produced a visible download error and allowed retry.

The full run used a 12-second MP4 containing the 00:30–00:42 **ԱԶԱՏ ԵՄ ՀԻՄԱ** excerpt. Media decoding succeeded. The three MDX tiles took **223.4 s** from the first tile to resampling. The subsequent model download from the static mirror and initialization ended in the same **60.09 MB** allocation failure. The page displayed the error and produced no editable lyrics. Total elapsed time from Create draft to failure was **388.9 s**. The static origin recorded 16 GETs across the tests and zero uploads. Download timings are for this mirror, not residential internet estimates.

No smaller model was tested or substituted. The original full Alo Alo MP3 and a second matched song comparison remain prerequisites for changing checkpoints. [Upstream browser example](https://github.com/ggml-org/whisper.cpp/tree/v1.8.2/examples/whisper.wasm)

## Repeat the prototype

The `stage.py` utility is for the developer staging the site. A visitor only needs the page and a browser. From the repository root, in the companion's Python environment:

```powershell
python experiments/browser-song/stage.py tests/.artifacts tests/.artifacts/browser-song-site
```

Serve that directory as static HTTPS with the following headers. Serve JavaScript, including the embedded Whisper runtime, as UTF-8 and serve WASM as `application/wasm`. Serve the model files as static binary assets. Keep them out of the initial page response. No companion endpoint or media-upload route is required.

```http
Cross-Origin-Opener-Policy: same-origin
Cross-Origin-Embedder-Policy: require-corp
```

For a clean-profile cancellation and full-flow check, point this developer test at the staged URL with a matching ChromeDriver and local test recordings:

```text
python experiments/browser-song/check_browser.py HTTPS_URL CHROMEDRIVER SAMPLE.mp3 SAMPLE.mp4 --result browser-result.json
```

The check exits unsuccessfully if no editable draft is produced. The public QA link continues to run its previously published version.

## Hosted alternative for approval

Keep the public editor static. After a user chooses a file, show a separate **Upload audio and create draft** confirmation explaining the provider, what leaves the device, and when it is deleted. Extract audio in the browser so video frames stay on the device. A private, short-lived GPU job would run the checksum-pinned separator, FFmpeg preparation and native Armenian Whisper with the verified decoder settings. Return the raw draft, let the user edit it, and start alignment only on request. Delete audio, stems and transcripts when the job finishes, fails or is cancelled, with an expiry for abandoned jobs. Keep media and transcripts out of application logs.

Illustrative Modal compute pricing for one L4, two physical CPU cores and 8 GiB RAM totals about **$0.015 per billed minute**, or **$0.075 for five minutes**. This is a resource estimate, not a measured song runtime. Include cold-start time, storage and any transfer charges in a pilot. Require owner approval of a spending limit before provisioning, and enforce job timeouts, concurrency limits and a daily cap before opening the service publicly. [Modal resource pricing](https://modal.com/pricing)
