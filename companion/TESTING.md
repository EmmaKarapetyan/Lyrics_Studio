# Armenian Song mode verification

## Audio preparation regression

For the 00:30–00:42 excerpt of ԱԶԱՏ ԵՄ ՀԻՄԱ, the updated companion and the standalone `alo_whisper.py` produced byte-identical mono Float32 stems (SHA-256 `c56a059e267028fef1650ea076a963fcda513011b38ab07d3db1f2f14a6579ff`) and final 16 kHz WAVs. Both used the same decoded stereo samples, FFmpeg and pinned MDX model. The independent standalone separator and resampler took 434.9 s under load.

| Preparation | 16 kHz WAV SHA-256 | PCM payload SHA-256 |
| --- | --- | --- |
| Prior companion, commit `18b6661` | `0cb67bdd84aa6f09feb44a32fe0320f58f0ee4730fa06eb3e22eee97648d70bd` | `bc22b771475d650ef480162948fabcccdfbfd3d730ceea514b63f35db16351ec` |
| Corrected companion and standalone reference | `83ee950b5b0087de4f7114b5640bdde8dcfd47b667917ae243a30174f6de7bfc` | `a380c7a3e98d55a58c0462d414122cd2498baa2298c2eb4a0426e433675c1237` |

The clip SHA-256 was `468f2c9dcd89f5c71c3b928bd84e36630b3f4d278d7977f56167e1d268caef51`. All decoder comparisons used the same whisper.cpp CLI (SHA-256 `efd28cabd3d7b794d231d78e5c5df56d70bf88f7306f0f5f5c5291311f7661ed`), two threads, the pinned checkpoint, Armenian and no prompt. With the application’s default beam decoder, the old and new preparations produced byte-identical raw transcripts (SHA-256 `787f4da62f4ea70dcf2b2a8d737deaf4d79d6d56a346960bcd35824778dc83fd`). The raw text is quoted in the initial measurements below. The old run took 421.8 s for preparation and 1,511.4 s for transcription. The new run took 343.1 s and 1,633.3 s respectively. Machine load differed between runs.

On the same corrected WAV, greedy decoding (`-bs 1 -bo 1 -nf`) took 931.6 s and produced the same raw draft hash as beam. This excerpt establishes no accuracy advantage for either decoder. The application continues to use its existing decoder. The saved WAVs, raw transcripts, hashes and timings are indexed in `tests/.artifacts/astra-azat/comparison.json` in the test checkout.

Run `python -m unittest discover -s tests -p test_song_preparation.py` in the companion environment to check the STFT at both sides of the tile boundary, the partial final tile, Float32 headroom and final PCM16 quantization.

The supplied handoff reports a full-song comparison on the original 146.256 s Alo Alo MP3. This checkout had only the first-half MP4, so that full-song comparison could not be independently reproduced here.

## Initial prototype measurements

Tested locally on the Windows desktop with the models and commands in [the companion guide](README.md). Both recognizers consume the same saved 16 kHz, mono PCM vocal stem for each clip. Dictionary corrections are off. The baseline is the branch's no-lyrics recognizer, Meta Omnilingual 300M v2, with the Armenian token filter and greedy decoding. The separate MMS aligner needs supplied lyrics.

| Source | Excerpt | Vocal separation | Raw Meta output |
| --- | --- | ---: | --- |
| Yana Hovhannisyan, Alo Alo, first-half video | 00:30–00:42 | 502.7 s | ր ր ր  ր նր ր մր ր |
| ԱԶԱՏ ԵՄ ՀԻՄԱ | 00:30–00:42 | 421.8 s | դովերջացացես սոտգրքնոմեր դոմերշվացես այց տոտրքոդրեցիր այդ լ րոցյոնը քանչեցիրնո |
| Armenian speech sample | Full clip, about 6.7 s | 138.3 s | այն մեզ տվել է գնացքը ավտոմեքենան եւ շատ այլ փոխադրման սարքեր |

Separation times are wall-clock observations on this machine under load. Downloads are excluded. The song excerpts lack verified, time-matched reference lyrics, so their drafts cannot establish a word error rate or reliably distinguish an invented word from a misheard one.

The two-thread Meta inference times on the saved stems were 103.1 s for Alo Alo, 74.2 s for ԱԶԱՏ ԵՄ ՀԻՄԱ, and 26.0 s for speech, excluding session initialization. The optional Alo Alo Whisper comparison was stopped to free resources for the live editor test.

On **ԱԶԱՏ ԵՄ ՀԻՄԱ**, the exact Vana checkpoint with whisper.cpp v1.8.2, OpenBLAS, two CPU threads and `-l hy` returned:

> Դու վերջացած ես, սուտը կրկնում էր, դու մերժված ես, բայց դու տեր կոտրեցիր այդ լռությունը, կանչեցիր նոր անունը:

The local lyric sheet contains «Դու վերջացած ես» and «Դու մերժված ես». Whisper recovered both phrases and their word boundaries. Its «նոր անունը» differs from the sheet’s «նոր անունով». Native transcription took 1,511.4 seconds, including model load, separately from separation. This desktop run supports offering an editable opt-in draft. It does not establish a default for Armenian songs.

Desktop Chrome passed the pasted-lyrics visibility, missing-model and active cancellation tests. The existing editor regression checks passed for video controls and canvas recording, and a focused full MP4 export verified the original audio and sampled caption boundaries. The Pages packaging regression also passed. The broad editor suite was interrupted during unrelated scroll checks.

Replaying the saved native **ԱԶԱՏ ԵՄ ՀԻՄԱ** response through the editor produced an exact text match with the raw file, zero timed captions, and playback from the original media URL. Clicking **Time with AI** then aligned the text successfully with the existing MMS workflow.

The live speech test uploaded the original clip to the loopback companion through Chrome. The worker took **193.7 s** for separation and **1,297.2 s** for Whisper. Its 16 kHz stem was byte-identical to the saved Meta input (SHA-256 `fda460a32d5ec99f7ad72a593baaef5eabaceb95fad74b02cdc16f4a6f705465`). The raw Whisper result was:

> Այն մեծ տվել է գնացքը, ավտոմեքենան և շատ այլ փոխադրման սարքեր։

The Meta draft above says «մեզ տվել է», whereas Whisper says «մեծ տվել է». Chrome verified that the editor received the complete raw response, left timing manual and played the original source.

The published whisper.cpp Windows executable failed its startup check with an illegal instruction on this CPU. A local build of the same release loaded the checksum-verified Vana checkpoint. The official browser demo probe on this host failed during WebAssembly initialization before loading a checkpoint. Browser-only inference with this checkpoint is unverified.
