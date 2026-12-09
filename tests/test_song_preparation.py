import subprocess
import tempfile
import unittest
import wave
from importlib.util import find_spec
from pathlib import Path
from types import SimpleNamespace

if any(find_spec(module) is None for module in ("numpy", "scipy", "imageio_ffmpeg")):
    raise unittest.SkipTest("Audio preparation tests require the local companion dependencies.")

import numpy as np
from imageio_ffmpeg import get_ffmpeg_exe
from scipy.fft import rfft
from scipy.signal.windows import hann

from companion.pipeline import isolate, resample_vocals


class SongPreparationTest(unittest.TestCase):
    def test_tile_edges_and_final_partial_tile(self):
        fft, hop, length, trim = 7680, 1024, 255 * 1024, 3840
        step = length - 2 * trim
        t = np.arange(step + 8192) / 44100
        stereo = np.column_stack((1.6 * np.sin(2*np.pi*700*t),
                                  1.3 * np.sin(2*np.pi*700*t))).astype("float32")
        window = hann(fft, sym=False).astype("float32")
        calls = []

        def check_frames(_, inputs):
            x = inputs["mix"]
            self.assertEqual(x.shape, (1, 4, 3072, 256))
            start = len(calls) * step - trim
            for frame in (0, 1, 4, 248, 254, 255):
                tile_indices = frame * hop - trim + np.arange(fft)
                source_indices = start + tile_indices
                valid = ((tile_indices >= 0) & (tile_indices < length)
                         & (source_indices >= 0) & (source_indices < len(stereo)))
                frame_audio = np.zeros((2, fft), dtype="float32")
                frame_audio[:, valid] = stereo[source_indices[valid]].T
                expected = rfft(frame_audio * window)[:, :3072]
                expected[:, :3] = 0
                np.testing.assert_allclose(x[0, 0::2, :, frame], expected.real, atol=1e-5)
                np.testing.assert_allclose(x[0, 1::2, :, frame], expected.imag, atol=1e-5)
            calls.append(start)
            return [x]

        session = SimpleNamespace(get_inputs=lambda: [SimpleNamespace(name="mix")], run=check_frames)
        with tempfile.TemporaryDirectory() as folder:
            stem = Path(folder) / "stem.f32"
            isolate(session, stereo, stem)
            samples = np.fromfile(stem, dtype="<f4")
            self.assertEqual(calls, [-trim, step-trim])
            self.assertEqual(samples.size, len(stereo))
            self.assertGreater(samples.max(), 1.4)
            np.testing.assert_allclose(samples[step-64:step+64],
                                       stereo[step-64:step+64].mean(axis=1)*1.021, atol=.002)

    def test_only_quantize_after_resampling(self):
        with tempfile.TemporaryDirectory() as folder:
            stem, wav = (Path(folder) / name for name in ("stem.f32", "vocals16.wav"))
            # The high-frequency component exceeds full scale and must survive until downsampling.
            t = np.arange(44100) / 44100
            signal = 1.5*np.sin(2*np.pi*14000*t) + .18*np.sin(2*np.pi*440*t)
            signal.astype("<f4").tofile(stem)
            ffmpeg = [get_ffmpeg_exe(), "-nostdin", "-loglevel", "error", "-y"]
            resample_vocals(ffmpeg, stem, wav)
            reference = subprocess.check_output(ffmpeg + ["-f", "f32le", "-ar", "44100", "-ac", "1",
                "-i", str(stem), "-ar", "16000", "-f", "f32le", "pipe:1"])
            expected = np.rint(np.frombuffer(reference, "<f4")*32768).clip(-32768, 32767)
            with wave.open(str(wav), "rb") as output:
                self.assertEqual(output.getparams()[:4], (1, 2, 16000, 16000))
                actual = np.frombuffer(output.readframes(16000), "<i2")
            np.testing.assert_allclose(actual, expected, atol=1, rtol=0)
