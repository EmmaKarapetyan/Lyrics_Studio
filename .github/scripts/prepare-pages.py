"""Build only the production site from main."""
import shutil
import sys
from pathlib import Path

production, output = map(Path, sys.argv[1:3])
production_sha = sys.argv[3]

def build(source, destination, revision):
    destination.mkdir(parents=True, exist_ok=True)
    for name in ['index.html', 'styles.css', 'app.js', 'align.js', 'aligner-worker.js', 'caption-layout.js', 'frame-encoder.js', 'session-store.js', '.nojekyll', 'screenshot.png', 'LUCIDE-LICENSE.txt']:
        if (source / name).is_file(): shutil.copy2(source / name, destination / name)
    if (source / 'fonts').is_dir(): shutil.copytree(source / 'fonts', destination / 'fonts')
    version = revision[:12]
    index = (destination / 'index.html').read_text(encoding='utf-8')
    index = index.replace('href="styles.css"', f'href="styles.css?v={version}"').replace('src="app.js"', f'src="app.js?v={version}"')
    (destination / 'index.html').write_text(index, encoding='utf-8')
    for name in ['app.js', 'aligner-worker.js']:
        text = (destination / name).read_text(encoding='utf-8')
        for dependency in ['align.js', 'aligner-worker.js', 'caption-layout.js', 'frame-encoder.js', 'session-store.js']:
            text = text.replace(f'"./{dependency}"', f'"./{dependency}?v={version}"')
        (destination / name).write_text(text, encoding='utf-8')
    (destination / 'revision.txt').write_text(revision + '\n', encoding='utf-8')

build(production, output, production_sha)
