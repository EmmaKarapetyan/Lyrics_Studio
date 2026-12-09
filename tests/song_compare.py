"""Compare the branch's raw Armenian greedy CTC decoding and Whisper on one vocal WAV."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import time
import wave

import numpy as np
import onnxruntime as ort


def meta_raw(session, tokens, pcm):
    allowed = [0] + [i for i, t in tokens.items() if re.fullmatch(
        r"[\u0531-\u0556\u0559-\u055f\u0560-\u058a0-9 .,!?;:«»“”'\"’()…—–-]", t)]
    previous = -1
    text = []
    for start in range(0, len(pcm), 256000):
        stop = min(len(pcm), start+256000)
        offset = max(0, start-16000)
        samples = pcm[offset:stop+16000]
        if len(samples) < 400 or np.max(np.abs(samples)) <= .0001:
            previous = -1
            continue
        x = (samples-samples.mean()) / np.sqrt(samples.var()+1e-7)
        logits, = session.run(["logits"], {"x": x[None].astype("float32")})
        frames = logits[0, (start-offset)//320:(stop-offset+319)//320]
        for index in np.take(allowed, np.argmax(frames[:, allowed], axis=1)):
            if index >= 4 and index != previous:
                text.append(tokens[index])
            previous = index
    return "".join(text).strip()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    for key in ("meta", "tokens", "whisper", "cli"):
        parser.add_argument("--"+key, type=Path, required=True)
    parser.add_argument("--threads", type=int, default=min(4, os.cpu_count() or 1))
    parser.add_argument("wavs", nargs="+", type=Path)
    args = parser.parse_args()
    if args.threads < 1:
        parser.error("--threads must be positive")
    tokens = {int(i): t for line in args.tokens.read_text(encoding="utf8").splitlines()
              if line for t, i in [line.rsplit(" ", 1)]}
    opt = ort.SessionOptions()
    opt.intra_op_num_threads = args.threads
    session = ort.InferenceSession(str(args.meta), opt, providers=["CPUExecutionProvider"])
    readings = []
    for path in args.wavs:
        with wave.open(str(path)) as wav:
            assert (wav.getframerate(), wav.getnchannels(), wav.getsampwidth()) == (16000, 1, 2)
            pcm = np.frombuffer(wav.readframes(wav.getnframes()), "<i2").astype("float32") / 32768
        t = time.monotonic()
        meta = meta_raw(session, tokens, pcm)
        elapsed = time.monotonic()-t
        (path.parent / "meta-raw.txt").write_text(meta, encoding="utf8")
        (path.parent / "meta-result.json").write_text(
            json.dumps(dict(seconds=elapsed, text=meta), ensure_ascii=False), encoding="utf8")
        readings.append((path, meta, elapsed))
    del session
    for path, meta, elapsed in readings:
        prefix = path.parent / "whisper-raw"
        t = time.monotonic()
        subprocess.run([str(args.cli), "-m", str(args.whisper), "-l", "hy", "-t", str(args.threads),
                        "-f", str(path), "-otxt", "-of", str(prefix)], check=True)
        result = dict(meta_seconds=elapsed, whisper_seconds=time.monotonic()-t, meta=meta,
                      whisper=prefix.with_suffix(".txt").read_text(encoding="utf8"))
        (path.parent/"comparison.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf8")
