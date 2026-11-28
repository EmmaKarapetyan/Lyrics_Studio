"""Ensure packaging preserves production and excludes the retired QA site."""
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
    def test_production_is_main_and_preview_is_not_published(self):
        archive = subprocess.check_output(['git', '-c', 'safe.directory=' + ROOT.as_posix(), 'archive', '--format=zip', 'main'], cwd=ROOT)
        with tempfile.TemporaryDirectory() as scratch:
            scratch = Path(scratch)
            production = scratch / 'production'
            zipfile.ZipFile(io.BytesIO(archive)).extractall(production)
            output = scratch / 'site'
            subprocess.run([sys.executable, str(ROOT / '.github/scripts/prepare-pages.py'), str(production), str(output), 'production12345'], check=True)
            for filename in ['app.js', 'align.js', 'aligner-worker.js', 'index.html', 'styles.css']:
                original = (production / filename).read_text(encoding='utf-8')
                actual = (output / filename).read_text(encoding='utf-8')
                self.assertEqual(re.sub(r'\?v=production12', '', actual), original, filename)
            self.assertFalse((output / 'preview').exists())
            self.assertNotIn('QA preview', (output / 'index.html').read_text(encoding='utf-8'))
            self.assertIn('frame-encoder.js?v=production12', (output / 'app.js').read_text(encoding='utf-8'))
            self.assertTrue((output / 'fonts/NotoSansArmenian.ttf').is_file())
            self.assertTrue((output / 'LUCIDE-LICENSE.txt').is_file())
            self.assertEqual((output / 'revision.txt').read_text(encoding='utf-8'), 'production12345\n')
            self.assertFalse((output / '.git').exists())
            self.assertFalse((output / 'tests').exists())
            self.assertFalse((output / '.qa-github.ps1').exists())

if __name__ == '__main__': unittest.main()
