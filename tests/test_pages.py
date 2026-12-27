"""Ensure QA packaging preserves production and isolates the candidate."""
import io
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
import zipfile

ROOT = Path(__file__).resolve().parents[1]

class PagesPackaging(unittest.TestCase):
    def test_production_is_main_and_preview_is_candidate(self):
        archive = subprocess.check_output(['git', '-c', 'safe.directory=' + ROOT.as_posix(), 'archive', '--format=zip', 'main'], cwd=ROOT)
        with tempfile.TemporaryDirectory() as scratch:
            scratch = Path(scratch)
            production = scratch / 'production'
            zipfile.ZipFile(io.BytesIO(archive)).extractall(production)
            output = scratch / 'site'
            subprocess.run([sys.executable, str(ROOT / '.github/scripts/prepare-pages.py'), str(production), str(ROOT), str(output), 'production12345', 'candidate12345'], check=True)
            for filename in ['app.js', 'align.js', 'aligner-worker.js', 'index.html', 'styles.css']:
                original = (production / filename).read_text(encoding='utf-8')
                actual = (output / filename).read_text(encoding='utf-8')
                self.assertEqual(re.sub(r'\?v=production12', '', actual), original, filename)
            preview = output / 'preview/qa-v2'
            self.assertIn('QA preview', (preview / 'index.html').read_text(encoding='utf-8'))
            self.assertTrue((preview / 'caption-effects.js').is_file())
            self.assertIn('caption-effects.js?v=candidate123', (preview / 'app.js').read_text(encoding='utf-8'))
            for part in range(8):
                for filename in ('parts.json', 'graph.bin'):
                    self.assertTrue((preview / 'song-browser' / str(part) / filename).is_file())
            self.assertTrue((preview / 'experiments/browser-song/separator.js').is_file())
            self.assertIn('song-mode.js?v=candidate123', (preview / 'app.js').read_text(encoding='utf-8'))
            self.assertTrue((preview / 'song-mode.js').is_file())
            self.assertIn('frame-encoder.js?v=candidate123', (preview / 'app.js').read_text(encoding='utf-8'))
            self.assertTrue((preview / 'fonts/NotoSansArmenian.ttf').is_file())
            self.assertFalse((preview / 'tests').exists())
            self.assertNotIn('QA preview', (output / 'index.html').read_text(encoding='utf-8'))
            self.assertIn('frame-encoder.js?v=production12', (output / 'app.js').read_text(encoding='utf-8'))
            self.assertTrue((output / 'fonts/NotoSansArmenian.ttf').is_file())
            self.assertTrue((output / 'LUCIDE-LICENSE.txt').is_file())
            self.assertEqual((output / 'revision.txt').read_text(encoding='utf-8'), 'production12345\n')
            self.assertFalse((output / '.git').exists())
            self.assertFalse((output / 'tests').exists())
            self.assertFalse((output / '.qa-github.ps1').exists())

if __name__ == '__main__': unittest.main()
