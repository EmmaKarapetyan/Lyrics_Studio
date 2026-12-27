"""Build production from main and an isolated QA candidate."""
import shutil
import sys
from pathlib import Path

production, candidate, output = map(Path, sys.argv[1:4])
production_sha, candidate_sha = sys.argv[4:6]

def build(source, destination, revision, preview=False):
    destination.mkdir(parents=True, exist_ok=True)
    for name in ['index.html', 'styles.css', 'app.js', 'align.js', 'transcribe.js', 'armenian-words.txt', 'aligner-worker.js', 'caption-layout.js', 'caption-effects.js', 'frame-encoder.js', 'session-store.js', '.nojekyll', 'screenshot.png', 'LUCIDE-LICENSE.txt']:
        if (source / name).is_file(): shutil.copy2(source / name, destination / name)
    if (source / 'fonts').is_dir(): shutil.copytree(source / 'fonts', destination / 'fonts')
    if (source / 'song-mode.js').is_file():
        shutil.copy2(source / 'song-mode.js', destination / 'song-mode.js')
    if (source / 'song-browser').is_dir():
        shutil.copytree(source / 'song-browser', destination / 'song-browser')
        workers = Path('experiments/browser-song')
        (destination / workers).mkdir(parents=True)
        for name in ('assets.js', 'separator.js'):
            shutil.copy2(source / workers / name, destination / workers / name)
    version = revision[:12]
    index = (destination / 'index.html').read_text(encoding='utf-8')
    index = index.replace('href="styles.css"', f'href="styles.css?v={version}"').replace('src="app.js"', f'src="app.js?v={version}"')
    if preview:
        index = index.replace('<title>Lyrics Studio</title>', '<title>Lyrics Studio — QA preview</title>')
        index = index.replace('<body>', f'<body><div style="padding:10px 16px;background:#493b13;text-align:center">QA preview · {version} · Test changes here. <a style="color:white" href="../../">Open current public version</a></div>')
    (destination / 'index.html').write_text(index, encoding='utf-8')
    for name in ['app.js', 'aligner-worker.js']:
        text = (destination / name).read_text(encoding='utf-8')
        for dependency in ['align.js', 'transcribe.js', 'aligner-worker.js', 'caption-layout.js', 'caption-effects.js', 'frame-encoder.js', 'session-store.js', 'song-mode.js']:
            text = text.replace(f'"./{dependency}"', f'"./{dependency}?v={version}"')
        (destination / name).write_text(text, encoding='utf-8')
    (destination / 'revision.txt').write_text(revision + '\n', encoding='utf-8')

build(production, output, production_sha)
build(candidate, output / 'preview' / 'qa-v2', candidate_sha, preview=True)
