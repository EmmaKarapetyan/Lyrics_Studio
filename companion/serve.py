"""Serve Lyrics Studio and its optional song worker on one loopback origin."""
import argparse
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import mimetypes
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import threading
from urllib.parse import urlsplit
from uuid import UUID

ROOT = Path(__file__).resolve().parents[1]
STATIC = {"index.html", "styles.css", "app.js", "align.js", "aligner-worker.js", "transcribe.js",
          "frame-encoder.js", "session-store.js", "caption-layout.js", "armenian-words.txt", "song-mode.js", "song-browser/draft.js", "song-browser/mms.js",
          "song-browser/last-use.json", "song-browser/tokens.json", "experiments/browser-song/assets.js", "experiments/browser-song/separator.js"}
STATIC.update(f"song-browser/{part}/{name}" for part in range(8) for name in ("graph.bin", "parts.json"))


def stop(process):
    if process.poll() is not None:
        return
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"], capture_output=True)
    else:
        os.killpg(process.pid, signal.SIGKILL)
    process.wait()


class Handler(BaseHTTPRequestHandler):
    def qa_origin(self):
        return (self.same_host() and getattr(self.server.args, "qa_preview", False)
                and self.headers.get("Origin") == "https://emmakarapetyan.github.io")

    def end_headers(self):
        if self.qa_origin() and self.path.startswith("/song-job/"):
            self.send_header("Access-Control-Allow-Origin", "https://emmakarapetyan.github.io")
            self.send_header("Vary", "Origin")
        super().end_headers()

    def do_OPTIONS(self):
        if not self.qa_origin() or not self.job_id(preflight=True):
            return self.send_error(403)
        self.send_response(204)
        self.send_header("Access-Control-Allow-Methods", "POST, DELETE")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Lyrics-Studio")
        self.send_header("Access-Control-Allow-Private-Network", "true")
        self.end_headers()

    def same_host(self):
        return self.headers.get("Host") == f"127.0.0.1:{self.server.server_port}"

    def job_id(self, preflight=False):
        if not self.same_host():
            return None
        if self.headers.get("Origin") != "http://" + self.headers["Host"] and not (
            self.qa_origin() and (preflight or self.headers.get("X-Lyrics-Studio") == "song")
        ):
            return None
        try:
            prefix, value = self.path.rsplit("/", 1)
            return str(UUID(value)) if prefix == "/song-job" else None
        except ValueError:
            return None

    def do_GET(self):
        name = urlsplit(self.path).path.lstrip("/") or "index.html"
        path = (ROOT / name).resolve()
        if not self.same_host() or not (name in STATIC or path.is_relative_to(ROOT / "fonts")) or not path.is_file():
            return self.send_error(404)
        data = path.read_bytes()
        if name == "index.html":
            data = data.replace(b"<body>", b'<body data-song-companion="local">', 1)
        self.send_response(200)
        self.send_header("Content-Type", mimetypes.guess_type(name)[0] or "application/octet-stream")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_DELETE(self):
        key = self.job_id()
        if not key:
            return self.send_error(403)
        with self.server.lock:
            if key in self.server.jobs:
                self.server.jobs[key].set()
        self.send_response(204)
        self.end_headers()

    def do_POST(self):
        key = self.job_id()
        if not key:
            return self.send_error(403)
        try:
            size = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            return self.send_error(400)
        if not 0 < size <= 2**31:
            return self.send_error(413)
        cancel = threading.Event()
        with self.server.lock:
            if self.server.jobs:
                return self.send_error(409, "A song job is already running")
            self.server.jobs[key] = cancel
        try:
            with tempfile.TemporaryDirectory(prefix="lyrics-song-") as temp:
                work = Path(temp)
                source = work / "source"
                with source.open("wb") as output:
                    while size and not cancel.is_set():
                        chunk = self.rfile.read(min(size, 1024*1024))
                        if not chunk:
                            return
                        output.write(chunk)
                        size -= len(chunk)
                self.send_response(200)
                self.send_header("Content-Type", "application/x-ndjson")
                self.end_headers()
                if cancel.is_set():
                    return
                self.event(stage="Loading models")
                args = self.server.args
                cmd = [sys.executable, str(ROOT / "companion/pipeline.py"), str(source), temp,
                       str(args.models.resolve()), str(args.cli.resolve())]
                with (work / "worker.log").open("wb") as log:
                    proc = subprocess.Popen(cmd, stdout=log, stderr=log, start_new_session=os.name != "nt")
                    try:
                        while proc.poll() is None:
                            if cancel.wait(.5):
                                return
                            stage = work / "stage.txt"
                            self.event(stage=stage.read_text(encoding="utf8") if stage.exists() else "Loading models")
                    finally:
                        stop(proc)
                if proc.returncode:
                    detail = (work / "worker.log").read_bytes()[-2048:].decode("utf8", "replace").strip().splitlines()
                    self.event(error=detail[-1] if detail else "Song worker failed.")
                else:
                    self.event(**json.loads((work / "result.json").read_text(encoding="utf8")))
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        finally:
            with self.server.lock:
                self.server.jobs.pop(key, None)

    def event(self, **message):
        self.wfile.write((json.dumps(message) + "\n").encode())
        self.wfile.flush()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--models", type=Path, required=True)
    parser.add_argument("--cli", type=Path, required=True)
    parser.add_argument("--qa-preview", action="store_true", help="Allow Song jobs from the GitHub Pages QA editor on port 8766.")
    parser.add_argument("--port", type=int)
    args = parser.parse_args()
    port = args.port if args.port is not None else (8766 if args.qa_preview else 8765)
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.args, server.jobs, server.lock = args, {}, threading.Lock()
    print(f"Open http://127.0.0.1:{server.server_port}/", flush=True)
    server.serve_forever()
