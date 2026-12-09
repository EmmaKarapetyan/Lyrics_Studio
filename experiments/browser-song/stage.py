"""Build a static browser-only test directory. No publication or media upload."""
import argparse
import hashlib
import os
from pathlib import Path
import shutil
import urllib.request


RUNTIMES = {
    "main.js": ("https://whisper.ggerganov.com/main.js",
                "f4cb3952b5a5b2e642bda51d2d6828d747b05ad589342aa5a57cb1c8ac8527a9"),
    "KissFFT.js": ("https://cdn.jsdelivr.net/npm/kissfft-js@0.1.8/src/KissFFT.js",
                   "5c9db936a1816ab13da3c4373a8edb826c75d8a7718d6f8967b9f8bebb13c44d"),
    "ort.wasm.min.js": ("https://cdn.jsdelivr.net/npm/onnxruntime-web@1.22.0/dist/ort.wasm.min.js",
                        "65e09376df69107e881b5c34d2d37aed333a366b6d941073ec518168e269b87d"),
    "ort-wasm-simd-threaded.mjs": ("https://cdn.jsdelivr.net/npm/onnxruntime-web@1.22.0/dist/ort-wasm-simd-threaded.mjs",
                                   "30dd851d9c00622940500f71ddd2ff8820c5cb65270816080175b958705385a8"),
    "ort-wasm-simd-threaded.wasm": ("https://cdn.jsdelivr.net/npm/onnxruntime-web@1.22.0/dist/ort-wasm-simd-threaded.wasm",
                                    "71aef04959c5c1b6de461b6538e2058e306610034a85aad2742d0c7fd4533fe4"),
}
MODELS = {
    "UVR-MDX-NET-Voc_FT.onnx": "534b2070fcc7df514b13ef660dc8cbb328679c2374d04354a5c42bb14ecce111",
    "ggml-large-v3-turbo-hy.bin": "381e511b099560f3eeb0c988ad4658a7fe0d169fb78421ec381b2043fb01c793",
}


def check(path, expected):
    with path.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != expected:
            raise ValueError(f"Unexpected contents of {path.name}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("models", type=Path)
    parser.add_argument("destination", type=Path, help="New directory outside the source tree")
    parser.add_argument("--runtime-cache", type=Path, help="Optional local directory containing the pinned runtime files")
    args = parser.parse_args()
    args.destination.mkdir(parents=True, exist_ok=False)
    assets = args.destination / "assets"
    assets.mkdir()
    for name, (url, checksum) in RUNTIMES.items():
        dest = assets / name
        if args.runtime_cache:
            shutil.copyfile(args.runtime_cache / name, dest)
        else:
            urllib.request.urlretrieve(url, dest)
        check(dest, checksum)
    for name, checksum in MODELS.items():
        source = args.models / name
        check(source, checksum)
        try:
            os.link(source, assets / name)
        except OSError:
            shutil.copyfile(source, assets / name)
    for name in ("index.html", "prototype.js", "assets.js", "separator.js", "whisper.js"):
        shutil.copyfile(Path(__file__).with_name(name), args.destination / name)
