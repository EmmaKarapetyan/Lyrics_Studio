# Armenian Song mode in the browser

Choose an MP3 or a browser-decodable video, leave Lyrics empty and click **Armenian Song mode · Create draft**. The first run downloads about 743 MB of weights on demand, plus the WebAssembly runtime. Use a desktop browser with sufficient disk space for its private model cache. Cancelling stops the active worker. Completed downloads can be reused on the same origin. The app sends no recording to a server.

Song mode runs UVR-MDX-NET-Voc_FT on stereo audio at 44.1 kHz, mixes the vocal stem to mono and resamples to 16 kHz. Meta MMS uses the Eastern Armenian adapter (hye) and its 103-token output vocabulary. Recognition uses greedy CTC decoding on normalized ten-second windows with one second of context. The editor receives the raw result. The original media stays available for playback and manual **Time with AI** alignment.

## Model sources

- [Meta MMS and the Eastern Armenian adapter](https://huggingface.co/facebook/mms-1b-all/tree/3d33597edbdaaba14a8e858e2c8caa76e3cec0cd). Use adapter.hye.safetensors and the hye entry in vocab.json. Meta publishes MMS under CC BY-NC 4.0.
- [Q4 ONNX backbone](https://huggingface.co/onnx-community/mms-1b-all-ONNX/tree/7f9f4f0eedeb1c5af07184cf3aadcdcab2637a92/onnx). Use model_q4.onnx. The browser substitutes the Armenian adapters and output head into the quantized backbone and loads eight groups of six encoder layers in sequence.
- [UVR-MDX-NET-Voc_FT](https://huggingface.co/Blane187/all_public_uvr_models/blob/fddec39677560e41e3194f24a9e4c4cd32ef0e83/UVR-MDX-NET-Voc_FT.onnx). Browser runtime dependencies are onnxruntime-web 1.22.0 and kissfft-js 0.1.8.

## Reproduce

To rebuild the graph metadata, place the three pinned MMS files in a directory named sources as base-q4.onnx, hye.safetensors and vocab.json. Use Python 3.11 and onnx 1.17.0.

    python tools/build_mms_hye.py sources song-browser

Serve the repository over static HTTPS. The browser test uses Selenium and a matching ChromeDriver and creates a fresh profile.

    python tests/test_song_browser.py --url HTTPS_URL --driver CHROMEDRIVER --clip SONG.mp3

The previous native Whisper benchmark is documented in companion/TESTING.md.

## Recognition check

On the saved isolated vocals from the 00:30-00:42 song excerpt in the native benchmark, the browser MMS worker returned the following raw text:

> ը e ոդe քobը ի lը bը

The previous native Whisper run on those vocals recognized several complete phrases. The mixed-script MMS result missed those phrases. On the 6.7-second Armenian speech sample, the same Armenian MMS weights in native ONNX Runtime returned:

> այն մեզ տվել է գնացքը ավտոմեքենան և շատ այլ փոխադրման սարքեր

These examples have no independently verified lyric reference. Full-song accuracy and mobile performance remain unmeasured.

A fresh Chrome profile processed a 12-second MP3 in 20 min 53 s, including downloads. Vocal separation took about 12 min and MMS initialization/inference after download took 6 min 27 s, under concurrent CPU load. The editor received an editable but inaccurate draft, preserved the original playback source and enabled manual timing. Cancellation, pasted-lyrics visibility, and a simulated worker load failure with an MP4 were checked. The initial smoke script had a misencoded Armenian assertion; a separate live editor check verified the result. The committed assertion uses Unicode code points.
