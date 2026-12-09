"""CPU song transcription. Work files belong to one private job directory."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import time

WHISPER_SHA = "381e511b099560f3eeb0c988ad4658a7fe0d169fb78421ec381b2043fb01c793"
WHISPER = "ggml-large-v3-turbo-hy.bin"
MDX = "UVR-MDX-NET-Voc_FT.onnx"
MDX_SHA = "534b2070fcc7df514b13ef660dc8cbb328679c2374d04354a5c42bb14ecce111"


def isolate(session, stereo, output):
    import numpy as np
    from scipy.fft import rfft, irfft
    from scipy.signal.windows import hann

    fft, hop, frames = 7680, 1024, 256
    window = hann(fft, sym=False).astype("float32")
    length = (frames - 1) * hop
    margin = fft // 2
    step = length - 2 * margin
    norm = np.zeros(length + fft, dtype="float32")
    for f in range(frames):
        norm[f * hop:f * hop + fft] += window ** 2
    with output.open("wb") as stem:
        for start in range(0, len(stereo), step):
            left = start - margin
            tile = np.zeros((2, length), dtype="float32")
            lo, hi = max(0, left), min(len(stereo), left + length)
            tile[:, lo-left:hi-left] = stereo[lo:hi].T
            # Center the STFT on this tile with silence at each edge.
            audio = np.pad(tile, ((0, 0), (margin, margin)))
            slices = np.lib.stride_tricks.sliding_window_view(audio, fft, axis=1)[:, ::hop]
            spec = rfft(slices * window).transpose(0, 2, 1)
            planes = np.stack([spec.real, spec.imag], axis=1).reshape(1, 4, fft//2+1, frames)
            x = np.ascontiguousarray(planes[:, :, :3072])
            x[:, :, :3] = 0
            y, = session.run(None, {session.get_inputs()[0].name: x})
            spectrum = (y[0, 0::2] + 1j * y[0, 1::2]).mean(axis=0)
            chunks = irfft(spectrum.T, n=fft) * window
            summed = np.zeros_like(norm)
            for f, chunk in enumerate(chunks):
                summed[f*hop:f*hop+fft] += chunk
            begin = margin + fft//2
            end = begin + min(step, len(stereo)-start)
            vocals = summed[begin:end] / norm[begin:end] * 1.021
            stem.write(vocals.astype("<f4").tobytes())


def resample_vocals(ffmpeg, vocals, mono):
    subprocess.run(ffmpeg + ["-f", "f32le", "-ar", "44100", "-ac", "1", "-i", str(vocals),
                             "-ar", "16000", "-c:a", "pcm_s16le", str(mono)], check=True)


def run(source, work, models, cli, emit):
    work.mkdir(parents=True, exist_ok=True)
    emit("Loading models")
    for name, checksum in [(WHISPER, WHISPER_SHA), (MDX, MDX_SHA)]:
        with (models / name).open("rb") as file:
            if hashlib.file_digest(file, "sha256").hexdigest() != checksum:
                raise ValueError(f"{name} failed checksum verification.")
    if not cli.is_file():
        raise FileNotFoundError(f"Missing whisper.cpp CLI: {cli}")
    probe = subprocess.run([str(cli), "--help"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if probe.returncode:
        raise RuntimeError(f"whisper.cpp could not start (exit {probe.returncode}). Check the CPU build in companion/README.md.")
    import numpy as np
    import onnxruntime as ort
    from imageio_ffmpeg import get_ffmpeg_exe
    options = ort.SessionOptions()
    threads = min(4, os.cpu_count() or 1)
    options.intra_op_num_threads = threads
    session = ort.InferenceSession(str(models / MDX), options, providers=["CPUExecutionProvider"])
    ffmpeg = [get_ffmpeg_exe(), "-nostdin", "-loglevel", "error", "-y"]
    emit("Isolating vocals")
    started = time.monotonic()
    stereo = work / "stereo.f32"
    subprocess.run(ffmpeg + ["-protocol_whitelist", "file", "-format_whitelist",
                   "mov,mp3,wav,flac,ogg,matroska,webm,aac,aiff", "-i", str(source),
                   "-map", "0:a:0", "-ac", "2", "-ar", "44100", "-f", "f32le", str(stereo)], check=True)
    vocals = work / "vocals44.f32"
    isolate(session, np.memmap(stereo, dtype="<f4", mode="r").reshape(-1, 2), vocals)
    del session
    mono = work / "vocals16.wav"
    resample_vocals(ffmpeg, vocals, mono)
    separated = time.monotonic()
    emit("Transcribing Armenian")
    prefix = work / "draft"
    subprocess.run([str(cli), "-m", str(models / WHISPER), "-l", "hy", "-t", str(threads),
                    "-f", str(mono), "-otxt", "-of", str(prefix)], check=True)
    return dict(text=prefix.with_suffix(".txt").read_text(encoding="utf8"),
                separation_seconds=separated-started, transcription_seconds=time.monotonic()-separated)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    for key in ("source", "work", "models", "cli"):
        parser.add_argument(key, type=Path)
    a = parser.parse_args()
    def stage(name):
        print(name, flush=True)
        (a.work / "stage.txt").write_text(name, encoding="utf8")
    result = run(a.source, a.work, a.models, a.cli, stage)
    (a.work / "result.json").write_text(json.dumps(result, ensure_ascii=False), encoding="utf8")
