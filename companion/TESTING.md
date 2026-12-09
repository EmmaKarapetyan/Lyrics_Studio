# Armenian Song mode verification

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
