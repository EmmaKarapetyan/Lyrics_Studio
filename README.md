# Lyrics Studio

Make a lyric video in your browser: paste the lyrics, let AI time them to the song, fix the timing on a timeline, and export an MP4.

**Open it: [emmakarapetyan.github.io/Lyrics_Studio](https://emmakarapetyan.github.io/Lyrics_Studio/)**

![Lyrics Studio editor with a song loaded and lyrics on the timeline](screenshot.png)

It is free and needs no account. Your video or song never leaves your device: the AI timing and the video export run inside the browser.

## How to use

### 1. Load the song and the lyrics

1. Under **Video or audio**, choose your video or song (MP4, MP3, WAV or M4A). A song without video becomes a video with the lyrics on a black background.
2. Paste the lyrics into the **Lyrics** box, or click **Load .txt**. Each line of text becomes one subtitle. Empty lines and section tags such as `[Chorus]` are skipped.
3. Write the lyrics exactly as they are sung. If the chorus is sung three times, write it three times.

### 2. Time the lines: choose one of three ways

| | Time with AI | Tap along | Split evenly |
|---|---|---|---|
| What you do | wait | listen once and hold a button during each line | set every time yourself |
| How exact | good with clear vocals; check the orange lines | as exact as your timing | not at all until you edit |
| Best for | a computer | a phone or a computer | a short song, or a rough start |
| How long | several minutes, more on a slow computer | as long as the song | a moment, then your own work |

#### Time with AI

With an MP3 or video loaded and Lyrics empty, click **Armenian Song mode · Create draft** to isolate the vocals and transcribe them in the browser with Meta MMS and its Eastern Armenian adapter. The first run downloads about 743 MB of model weights. The recording stays on the device. Review the editable draft before clicking **Time with AI**. [Model details and browser test](song-browser/README.md)

For Armenian vocals, load your song or video, leave **Lyrics** empty and click **Time with AI**. The browser downloads the [Meta Omnilingual ASR CTC 300M v2 (INT8 ONNX, Apache 2.0)](https://huggingface.co/esigoing/orbit-align-v2/tree/e8e9c273ae261135d6a0fc81767acb6c91318eb7) on first use (about 366 MB). Audio stays on your device. Review the generated words and times in the editor. This speech model can mishear singing, especially over instruments. You can supply the optional isolated vocal track for a clearer signal. Undo restores the previous captions and lyrics.

For automatically transcribed lyrics, the decoder checks uncertain Armenian letters against local word counts from [FrequencyWords](https://github.com/hermitdave/FrequencyWords/tree/master/content/2018/hy) and [UD Armenian-ArmTDP](https://github.com/UniversalDependencies/UD_Armenian-ArmTDP/tree/r2.16). It can repair a single letter when the audio supports a familiar spelling. Missed words and substitutions that produce another valid word still need review. The combined vocabulary is distributed under [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/).

For lyrics you already have:

1. Click **Time with AI**.
2. The first time, the browser downloads the timing model (about 300 MB) and shows the progress. After that it is kept, and later runs start right away.
3. The AI listens to the whole song. The status line shows how far it is and about how many minutes are left. You can keep using the page, but leave the tab open.
4. When it is done, all lines are on the timeline. If the status line says *"The AI was not sure about lines 12, 47…"*, those lines are orange on the timeline. Check them first.
AI timing supports Latin, Armenian and Cyrillic scripts. Unsupported or partly unsupported lines are flagged orange and use guessed timing; use Tap along for those lines.

Play the video and fix any line that is off (step 3 below). An orange line turns back to normal when you change its times, or when you click **The times are right** in **Selected line**.

For better results with AI-made songs: if your song tool (for example Suno) gives you the vocals as a separate file, open **Have the vocals as a separate file?** and choose it. The AI then listens to the voice only, and the video still uses the full song.

#### Tap along

1. Click **Tap along**. The song starts from the beginning, and a bar appears at the bottom of the screen. The bar shows the next line.
2. When the singer starts that line, **press and hold** the big button. On a computer you can also hold Space or Enter.
3. **Let go** when the line ends. The bar moves on to the next line.
4. Do the same for every line. After the last line, tapping ends by itself: the song stops, and all lines are on the timeline with the times you tapped.

Good to know:

- People press a little after they hear a line begin, so the app moves every press and every release 0.15 seconds earlier.
- For a fast song, choose **Speed 0.75×** or **0.5×** in the bar. The times are still right for the song at normal speed.
- During an instrumental break, just do not press. A line disappears when you let go, so the screen stays empty during the break.
- **Stop** (or Esc) ends tapping early. The lines you tapped keep their new times; the remaining lines keep their exact earlier times, even if that creates overlaps.
- **To redo only part of a song,** select the first line you want to redo (in **All lines** or on the timeline) and click **Tap along** again. The app asks whether to start from that line. If you choose OK, playback starts 3 seconds before that line and the lines before it stay as they are. Choose Cancel to start from the beginning.
- If the Lyrics box and the lines on the timeline are different, Tap along starts over from the Lyrics box. It asks first.

#### Split evenly

1. Click **Split evenly**. A list appears under the buttons with every line and its start and end time. All lines get the same length.
2. Correct the text or the times in that list if you like. A quick way: click a row, type its real end time, then click **Re-split the lines after the selected one**. The lines after it share the rest of the song evenly.
3. Click **Next: put the lines on the timeline**. After a reload, attach the source again before re-splitting or committing a restored draft; unavailable duration never changes its timings.
4. Set the real times while the video plays: select a line and click **Start here** and **End here** at the right moments, or drag the line on the timeline.

Generated short cues keep their full timing precision when you click Next or re-split the remaining lines. There is no 50 ms minimum or project-wide caption count cap: for example, 241 and 300 lines both commit across a 12-second source. Invalid manual times identify the affected line and leave the saved draft timings unchanged.

### 3. Check and fix

Play the video and watch the subtitles.

On desktop, the editor beside Preview stays the same size across Selected line, Global style, Edit lines and All lines. Its top and bottom match the Preview card, including portrait sources, and switching tabs keeps the timeline in place. Scroll inside the editor to reach more controls; the tabs and Add line stay visible. Overflowing tabs include 56 px of trailing internal scroll space so the last control can move above the bottom edge. Short tabs add no spacer. Each tab remembers its scroll position. Keyboard focus reveals offscreen controls, and dragging a reorder grip near an edge scrolls the editor. Narrow windows stack the cards with the timeline below Preview.

Selected line groups Text, Timing, and Position & style. Global style groups Position, Typography, and Effects. Compact reset and Apply actions keep short override warnings beside them; optional help contains the longer guidance. Edit lines and All lines retain their text, timing, reorder, split, delete and playback actions.

To find your way on the timeline:

- Each line shows its number, the same number as in **All lines** and in the AI's messages.
- When you select a line, or click **Previous** / **Next**, the timeline scrolls to it.
- Click or drag along the time scale at the top of the timeline to move through the song.
- The mouse wheel scrolls the timeline sideways. To zoom in and out, use **Zoom**, Ctrl + wheel (Cmd + wheel on a Mac) or pinch on a touchpad.
- To hear one line again, click **Play line** in **All lines**.

To fix a line:

- **Move it in time:** drag it on the timeline, or drag its left or right edge to change when it starts or ends. An edge snaps to the playhead and to the edges of the other lines when it comes close. So the easiest way to set an end: pause the video where the line should end, then drag the right edge to the playhead. Hold Alt to drag without snapping.
- **Exact times:** in **Selected line**, type the start and end, or click **Start here** / **End here** at the current video position. Invalid, empty, negative or reversed ranges show an error beside the field and keep the last valid cue; they never create a surprise 50 ms line.
- **Many lines at once:** **Edit lines** shows every line with its text, start and end, so you can type them in one list.
- **Change the order:** in **Edit lines**, drag a line by its number, or click ▲ / ▼ next to it. The times stay in their places and the lines move: the moved line takes the times of its new place, and the lines it passes shift by one place. If the **Lyrics** box has the same lines, it gets the new order too, so Tap along still works.
- **Stable timeline lanes:** drag vertically to change only the lane, horizontally to change only time, or diagonally to change both. Trimming preserves the lane. A red block previews a collision in the target lane; dropping there restores that cue’s original time and lane. Use an empty lane for overlapping cues. Other cues never move to make room. Numeric edits, Start/End here and reordering also check collisions before changing the timeline. If a change needs another lane, choose **Apply using free lanes** or **Keep current timings**. Only changed cues may move lanes. Imported files with conflicting saved lanes get free lanes while keeping every cue time. Lanes and cue IDs survive Save/Open and Undo/Redo.
- **Preview player and fullscreen:** the black player frame uses compact white Play/Pause, speaker and fullscreen icons plus a small visible speed control, with a full-width seek track below them. Hover or focus the speaker to reveal the 0–100% volume slider; mute/unmute restores the previous listening level. The speed button shows the current rate, such as **1×**. Its options and the volume slider open in a reserved row below the seek track in normal and fullscreen views. Menus do not cover the picture, scrubber or other controls. Icon buttons keep their size when toggled. Controls sit below the caption picture so bottom and corner captions remain editable. Fullscreen includes captions and controls; Esc exits. Captions, outlines and boxes scale with the picture using the inline typography reference, preserving wrapping and proportions; export uses that reference too.
- **Position on the screen:** drag the subtitle in the preview or use X/Y. The box center follows the saved anchor exactly. **Box width** is its physical outer width, from 1–100% of the actual picture, excluding black bars. Backgrounds have zero horizontal padding, so switching them on or off leaves wrapping unchanged. At X=50 and Width=100%, both edges align with the picture. Narrow widths wrap into more rows without changing the chosen font size. Content outside the box or picture is clipped, with an overflow notice; increase width, reduce size, move inward or shorten the text. Preview, fullscreen and export share this layout. Warnings identify the affected line and distinguish an off-frame position, text taller than the frame, and a box too narrow for one whole grapheme. **Fit inside frame** moves only the selected caption without resizing it or changing other lines or timeline lanes; **Widen to …%** makes space for the widest grapheme. Both are undoable. If text is taller than the picture, increase width, reduce size or shorten it. Word wrapping keeps combining characters and joined emoji intact.
- **Global and local style:** changing any setting in **Global Style** applies that property to every existing cue and uncommitted draft, then uses it for new cues. For example, changing Y replaces custom Y positions but keeps each line’s custom X, font, size and slant. Font, weight, italic, size, box width, X/Y and effects all follow this rule. Selected Line edits stay local; a later global edit of the same property includes those lines again. Undo restores both the global setting and every local value it replaced. The blue handle moves the global position; its arrow keys change only the corresponding coordinate. Apply all replaces every local style with the current global values in one action. Independent local resets remain available.
- **Armenian fonts:** the main group offers Webstart Armenian (everyday), Kelvinch (classic serif), Bainsley (soft/rounded), OpenGOST Type B v0.7 (industrial), Tiny5 Duo (retro pixel), Noto Sans Armenian Condensed (fast lines), and TT2020 (typewriter). **Compare Armenian fonts** uses **«Բարև, ո՞նց ես։ Ե՛կ երգենք» · Verse 1** in every sample; clicking a sample applies that family globally. Weight and Italic remain separate controls. Noto Armenian remains a fallback without a regular picker entry. Mardoto, DejaVu Mono, Handjet and Noto Serif retain their assets and IDs for saved projects; their hidden legacy options appear as the selected value when loading such a project. The six Latin families stay in their own section. Condensed uses its Armenian faces for Armenian and the existing Noto Sans Latin face for English. Font notes distinguish real supplied variants from browser-synthesized styles.
- **Simultaneous captions:** cues draw at their exact saved anchors, ordered by start time and then stable cue ID. Later cues paint above earlier cues. Setting two cues to the same X/Y intentionally overlaps them; there is no automatic stacking or shrinking. Timeline lanes remain independent.
- **One line's text, size and width:** in **Selected line**.
- **All lines at once:** in **Global style**, set the text size, text color, an outline and a background box. Each change shows at once in the preview. Global size updates every line immediately; Undo restores prior custom sizes. Global size accepts 12–120 px; local size accepts 12–160 px. Out-of-range values show a hint while typing and display the clamped committed number on blur. Font size stays fixed. Global Box Width is beside Size, accepts 1–100%, replaces only local widths, and sets the width inherited by new lines. Older projects without a global width use 80% while retaining their local widths. Settings that do nothing yet are greyed out (the outline color until the outline has a width, the box color and opacity until the box is on). **Reset defaults** restores the complete global style, replacing local values for those properties; Undo restores the previous global and local settings.
- **Split** (in **All lines**) cuts a line in two, **Delete line** (in **Selected line**) removes it, and **+ Add line** adds a new one at the playhead. If less than one second remains, no cue is added automatically: choose an explicit two-second line ending at the media boundary (or the whole clip if shorter), move the playhead earlier, or cancel. The offer identifies the free lane; existing cues never move. The added line is undoable. **Undo** takes back any change. When you scroll down and the buttons at the top are out of sight, **Undo** and **Redo** also float in the bottom-right corner of the screen.

When paused in a gap, **No active caption at this time** explains the empty picture. Global style also has a separate Latin/Armenian swatch. **Preview selected line** seeks to its start only when requested; style changes never insert a sample into the video or seek automatically.

End-of-media insertion offers and their status guidance close together when you seek, start playback or change the source. Their Add action shows the exact insertion range; an old action cannot insert at the previous playhead position.

**Text animation.** In Global style, choose independent Start and End effects below Background and above More typography. Each can fade, slide up or down, bounce, zoom, soft pop, or use no animation. Start also offers Typewriter, Word Reveal, Blur In, Wipe In, Soft Glow, Tilt In, and Underline Draw. End also offers Blur Out, Wipe Out, and Letter Erase. These effects use the corresponding duration and keep the background fixed. Wipes travel left to right across each wrapped row. Letter Erase removes one visible character at a time from the end. In Selected line, override either end or choose Use global. On the shared duration track, drag the blue circle to set the start duration and the amber square to set when the end effect begins. The labels show durations in seconds. Use either Auto button to restore automatic timing (up to 0.28 s or 22% of the line). If both transitions together exceed the line length, Preview and MP4 export shorten them proportionally. Moving a handle while the effects are shortened sets the split. The opposite effect keeps its saved duration or Auto setting and uses it again when there is room.

### 4. Export the video

Click **Export High Quality Video**. The browser renders frames at exact source timestamps, then adds the original audio and downloads the MP4. Keep the tab open until the download starts. Export currently requires Chrome or Edge with WebCodecs; rendering and conversion speed depend on video size and your computer. The output keeps the picture aspect ratio and rounds odd display dimensions up to even H.264 dimensions, adding a minimal letterbox when needed. An audio-only source becomes 1920×1080. Short or missing audio never cuts off the picture or its tail captions; longer audio is trimmed to the source timeline. Source and editing controls are locked for the job; **Cancel export** releases them. Rendering begins at source time zero, including captions shorter than 250 ms. Fonts finish loading before rendering.

### Start a new video

Click **Clear everything** at the bottom of the page. It removes the video or song, the lyrics, all lines and the style. If you change your mind, click **Undo**: everything comes back, including the video. This works until you close or reload the page. Saved browser recovery copies are kept; the button’s help, confirmation and completion message state this explicitly.

### Your work is saved

Everything except the video file, including uncommitted Split evenly drafts, is saved in the browser automatically and included in Save project. If you close the tab, open the page again and choose the same video to continue. To move your work to another device, use **Save project** and **Open project**.

If another tab saves a different version, this tab stops writing over the shared save and keeps a recovery draft. The warning offers **Download this tab’s project** and **Use this tab for autosave**. Choosing the latter preserves the other saved version too. **Recover saved browser drafts** labels each copy with a version number, Conflict copy / Previous version marker, timestamp, filename, line count and a lyric snippet. A read-only preview shows its lyrics, cue times and uncommitted lines before opening; picking a copy leaves current edits unchanged. Older backups remain available as Saved copy. Undo can undo opening a recovery. Conflicts survive reload, and concurrent saves are serialized in browsers that support Web Locks. Preview paths have separate save keys; existing QA preview drafts migrate without deleting the old copy.

Recovery copies contain text, settings and filenames in this browser, never media bytes. Clearing the current project keeps these recovery copies; clearing the site’s browser data removes them.

Recovery copies are immutable: later edits and normalization create a new version with a new identifier instead of rewriting an older copy. Unchanged content reuses the existing version across autosaves and reloads, including older browser drafts. Copies with missing or invalid timestamp metadata remain available and show **Original time unknown**. Taking over autosave preserves the other project’s original saved time when available.

### On a phone

- **Tap along** is the easiest way on a phone. The big button is made for a thumb.
- The timeline is right under the video. To edit on it, first tap a line to select it, then drag it or its edges. Swiping over lines that are not selected scrolls the timeline. Drag along the time scale at its top to move through the song.
- **Time with AI** also works, but it downloads 300 MB and is slow on a phone.
- Exporting a long video on a phone can be slow or run out of memory. If that happens, save the project, open it on a computer, and export there.

### Keyboard shortcuts

Click or tap the preview image to play or pause. Caption drags, scrubbing and preview controls do not trigger image playback. Space also toggles playback when you are not typing; focused buttons retain their normal keyboard actions.

Box Width and other numeric style controls use project Undo/Redo even while focused, restoring both the committed value and the preview. Text fields retain native text Undo.

| Key | Action |
|---|---|
| Space | Play or pause |
| ← / → | Previous or next line |
| Shift + ← / → | Move 1 second back or forward |
| Delete or Backspace | Delete the selected line |
| Space or Enter (hold) | During Tap along: the line is being sung |
| Esc | During Tap along: stop |
| Ctrl+Z / Ctrl+Y or Ctrl+Shift+Z | Undo or redo |
| Ctrl + mouse wheel | Zoom the timeline (with the pointer over it) |
| Alt (hold while dragging) | Drag a line or edge without snapping |
| Tab to a timeline clip, then Enter / Space | Select the named clip and seek to it |
| ← / → on a focused clip | Nudge by 0.05 s; Shift nudges by 0.5 s |
| ↑ / ↓ on a focused clip | Move to the previous / next lane, rejecting occupied lanes |
| ← / → / Home / End on a panel tab | Switch editing panels; selected state is exposed to assistive tools |
| Arrows on the Global position handle | Move global X/Y by 1%; Shift moves by 5% |

## How it works

- **AI timing is forced alignment, not transcription.** The lyrics are already known, so the app only has to find *when* each letter is sung. [Meta's MMS aligner](https://huggingface.co/onnx-community/mms-300m-1130-forced-aligner-ONNX) (wav2vec2, trained on more than 1000 languages) runs in the browser with [transformers.js](https://github.com/huggingface/transformers.js) and gives, for every 20 ms of audio, the probability of each Latin letter. The lyrics are written in Latin letters (Armenian and Cyrillic letters by how they sound), and a CTC Viterbi alignment finds the most likely timing of exactly those letters (`align.js`).
- **Why not Whisper:** the first version transcribed the song with Whisper and then matched the words to the lyrics. On Armenian songs Whisper recognised too little for any line to match, so every line fell back to an even split.
- **Export:** choose **Match source** (default), **30 fps** or **60 fps** beside Export. Output resolution and FPS are shown there; Match source checks source metadata before rendering and then displays the detected FPS. A source without a usable rate asks you to choose 30 or 60 explicitly. Audio-only exports use 30 fps under Match source. Canvas frames and all active captions use the selected rational frame clock. Source pictures are sampled inside each frame interval to avoid timestamp rounding repeats; cue timing stays on exact interval starts. WebCodecs encodes VP8 frames with explicit IVF timestamps (`frame-encoder.js`), so playback startup cannot shift the picture or captions. [FFmpeg compiled to WebAssembly](https://github.com/ffmpegwasm/ffmpeg.wasm) converts the picture to H.264 and adds audio from the original file. The final output is trimmed to source duration. Queues are bounded; cancel stops the encoder or converter. Browsers without the required VideoEncoder support get a clear compatibility message.
- **Code:** `index.html` (layout), `styles.css`, `app.js` (the editor), `align.js` (romanization and CTC alignment) and `aligner-worker.js` (runs the AI model in a background thread). There is no build step and no server code.

## Run it locally

Browsers block the app's modules when `index.html` is opened directly as a file, so start a small local server in this folder:

```text
python -m http.server 8765
```

Then open `http://localhost:8765`.

To try it on a phone on the same Wi-Fi network, start the server with `--bind 0.0.0.0` and open `http://<your computer's IP address>:8765` on the phone. If the phone cannot connect, allow Python through the Windows Firewall.

## Publishing

GitHub Pages publishes the editor from `main`:

- Public editor: https://emmakarapetyan.github.io/Lyrics_Studio/

The QA editor is available at https://emmakarapetyan.github.io/Lyrics_Studio/preview/qa-v2/ and is built from `fix/qa-v2`. Pushes to that branch publish its changes only under the preview path; the public root is rebuilt from `main` without candidate changes. The preview has a revision banner and isolated browser autosaves. The production backup remains available in Git. Cache versions cover all JavaScript modules.

### Regression checks

Run the browser tests with Python 3 and a ChromeDriver matching your Chrome installation:

```text
python tests/browser_regressions.py --driver /path/to/chromedriver --mp4
```

The suite uses only Python’s standard library, an isolated Chrome profile and synthetic media. `tests/fixtures/clock.webm` is a fixed browser-generated color/beep clip used to keep export checks reproducible; it contains no user content. It covers saved timing/coordinate migration, lane dragging and collisions, overlap rendering, complete undo/redo, blank lyrics import, draft save/reload, property-by-property global replacement and dragging, untapped cue preservation, script flags, minute rollover, keyboard focus, Play line, adding at EOF, stale AI results, fullscreen, encoded opening/overlap frames, export cancellation/source locking, and unreadable media recovery. `--mp4` also downloads FFmpeg WASM and checks the final MP4’s dimensions, duration, audio and sampled caption frames. Generated files stay in ignored `tests/.artifacts/`.

Player follow-up checks cover intermediate volume levels and mute restoration, fullscreen/inline/export typography proportions and wrapping, and global weight applied to custom first/second cues with Undo and persistence.

The C4 follow-up also tests global drag handles with full/partial local overrides, position-only resets, invalid and reversed time input, real Tab/blur size correction, saved size and clipping feedback, external toolbar/caption hit testing, paused-gap feedback, native keyboard clip nudges and accessible panel tabs.

For the next independent QA pass, repeat the original 18 report scenarios on the preview, including real Armenian singing, portrait/landscape exports, boundary frames near 4 and 8 seconds, very short media, and source-change attempts during each export stage. The follow-up suite covers QAV2-01 through QAV2-08: short/silent/long audio, odd portrait display dimensions, guarded restored drafts, numeric/Set/reorder/import lane collisions, paused captions, two real tabs with reload recovery and takeover, near-end Add, and dense English/Armenian layout. It also loads every font family and checks inherited/overridden weight and italic styles. Long/4K projects, physical touch devices, Safari and Firefox still need independent testing.

## Font sources and verification

The current additions are unmodified files from [Webstart](https://github.com/Webstart-LLC/webstart-armenian-font), [Kelvinch](https://www.dafont.com/kelvinch.font), [Bainsley](https://www.dafont.com/bainsley.font), [OpenGOST Armenian v0.7](https://github.com/ingenium-am/open-gost-arm/releases/tag/v0.7), [Tiny5 Duo](https://github.com/google/fonts/tree/main/ofl/tiny5duo), and [Noto Armenian](https://notofonts.github.io/armenian/). Their original OFL notices are bundled next to the font files. Webstart includes Light/Regular/Bold/Black; Kelvinch and Bainsley include regular, italic, bold and bold italic; Tiny5 Duo includes both variable upright and italic faces; Noto Condensed includes regular, semibold, bold and extra bold. OpenGOST Type B ships Regular only. The app uses browser synthesis where the author provides no italic or heavy face; it does not manufacture extra picker entries.

Legacy fonts and notices remain for saved-project compatibility: [Mardoto](https://github.com/vahanhovh/mardoto), [DejaVu](https://github.com/dejavu-fonts/dejavu-fonts/releases/tag/version_2_37), [TT2020](https://github.com/ctrlcctrlv/TT2020), and [Handjet](https://github.com/rosettatype/handjet). Mardoto retains its author repository’s Apache license, DejaVu its Bitstream/Arev license, and TT2020/Handjet their OFL notices. No GHEA Mariam, Dzeragir or Calama files are included.

`python tests/test_font_coverage.py` checks the actual cmap tables for Armenian uppercase/lowercase letters, և, Armenian full stop, question mark and emphasis mark in every native face. Browser regressions also compare Armenian glyph rasters so that a shared fallback cannot pass as a different font. Player checks assert fixed icon geometry, a full-width seek track, intermediate volume levels, keyboard-accessible options, and caption-aware fullscreen.

The 910c4f80 follow-up adds global-width inheritance, property isolation, local overrides, Add/Undo, Save/Open and draft-recovery checks. It tests zero horizontal padding, combining marks and joined emoji at tiny widths, distinct clipping reasons, local Fit/Widen actions and the export review. Actual landscape and portrait MP4s verify every fitted text row and full-width background edges while preserving a second caption's style and position. Before rendering, export lists clipped captions with their line numbers and reasons; choose a line to edit, return to the editor, or explicitly **Export as-is**. Placement is never changed automatically.

The 55d57b25 follow-up checks literal widths from 1–100%, exact overlap, fixed font sizes, short desktop scrolling, menu separation and fullscreen icon state. Real MP4 tests generate two-second 320×180 fixtures at 30 and 60 fps with a moving shape, per-frame binary time codes, timestamps and two timed tones. They decode every output frame to detect repeats/skips, verify frame count and duration, check caption boundaries, and measure tone onset within 30 ms. Separate 320×180 and 180×320 exports verify full-width background edges with short/long captions and box off/on. These tests do not establish 4K/60 performance.

## License

MIT. See [LICENSE](LICENSE). The embedded Lucide volume and fullscreen icons retain their ISC/MIT notices in [LUCIDE-LICENSE.txt](LUCIDE-LICENSE.txt).

Global **Apply all** makes every cue and draft inherit the current global style, even without editing a global value. It preserves text, timings and lanes; Undo restores the previous individual styles.

Source replacements are validated on a separate media element before committing the new file or filename. Rejected files retain the working source, playback position and project. Restored cues stay editable on the timeline but do not paint over the empty media prompt; overlays return when the reattached media has decoded data.

Export reviews captions extending beyond the attached source, distinguishing cut-short and entirely omitted lines. Exact end-boundary cues are accepted. Back to editor preserves all timings; Export anyway explicitly accepts source-length output without padding. Selected line keeps timing, size and width together, with property-specific resets; More style contains per-line typography. Global Style reserves space for property reapply buttons and collapsed typography/effect options.

Size and width Use global actions remain visible with fixed geometry. They are enabled only when the effective local value differs from the current global value; changing selection, global settings, Undo or Redo refreshes their state. Compact blue actions sit outside inputs, with readable disabled labels.

The reference-aligned panels use line/global headings, paired Font/Color fields, compact effect switches and smaller persistent property resets. X/Y remain sliders; global numeric inputs synchronize the slider, readout and caption immediately. Global handle dragging uses the same 0.1% position precision as these controls.

The simplified panels display effective font/weight/slant choices directly; their separate Use global buttons restore inheritance. Selected Reset clears local styling without changing text or timing. Global controls apply edits immediately; redundant reapply actions and help disclosures are absent from the visible editor. Center and the global position readout share a footer row.

Global edits take effect immediately. **Apply all** reapplies the current global style to every timed cue and draft without editing any global setting. It clears individual font, weight, italic, size, width and position overrides while preserving text, timing, cue IDs and lanes. Undo restores every previous override in one step.

The right editor permits native vertical scroll chaining (`overscroll-behavior-y: auto`). No wheel delta is cancelled, replayed or used to move the page from JavaScript. Panel layout and Global style behavior are unchanged. The browser regression suite checks small wheel steps at both edges of all four tabs, normal internal scrolling, fitting tabs, unchanged geometry/style state, and compositor-generated continuous wheel gestures against a plain native scroll container.

Chrome can keep a continuous gesture that started inside a scroller latched to it until the gesture ends, even with native chaining enabled. The continuous-input regression reports that browser behavior separately when it also occurs in the plain reference; it does not claim uninterrupted cross-edge handoff passed. These are automated input checks, not a physical trackpad test.
