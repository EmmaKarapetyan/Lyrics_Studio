"""Chromium UI checks; run with Python, Playwright, FFmpeg and Chromium installed."""
import argparse
import functools
import http.server
import json
from pathlib import Path
import subprocess
import tempfile
import threading

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]


class Handler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *_):
        pass


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--chrome", default="/usr/bin/chromium")
    parser.add_argument("--mp4", type=Path, help="Also export and save the test MP4")
    parser.add_argument("--proxy-cdn", action="store_true", help="Fetch pinned FFmpeg test dependencies through curl")
    args = parser.parse_args()
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Handler, directory=str(ROOT)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    with tempfile.TemporaryDirectory() as folder, sync_playwright() as pw:
        fixture = Path(folder) / "scene.webm"
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
                        "color=c=0x182440:s=640x360:r=30:d=4", "-c:v", "libvpx-vp9", str(fixture)], check=True)
        browser = pw.chromium.launch(executable_path=args.chrome, args=["--no-sandbox"])
        page = browser.new_page(viewport={"width": 1440, "height": 950}, accept_downloads=True)
        if args.proxy_cdn:
            def fetch_ffmpeg(route):
                url = route.request.url
                mime = "application/wasm" if url.endswith(".wasm") else "application/javascript"
                body = subprocess.check_output(["curl", "-fsSL", "--max-time", "30", url])
                route.fulfill(status=200, content_type=mime, body=body,
                              headers={"Access-Control-Allow-Origin": "*"})
            page.context.route("https://cdn.jsdelivr.net/npm/@ffmpeg/**", fetch_ffmpeg)
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.on("dialog", lambda dialog: (errors.append(dialog.message), dialog.dismiss()))
        page.goto(f"http://127.0.0.1:{server.server_port}/")
        page.set_input_files("#media", str(fixture))
        page.wait_for_function("document.querySelector('#video').readyState >= 2")
        legacy = {"lyrics": "Լույսի ճանապարհ\nԲառերն ապրում են", "blocks": [
            {"id": "a", "text": "Լույսի ճանապարհ", "start": 0.2, "end": 1.8},
            {"id": "b", "text": "Բառերն ապրում են", "start": 2.1, "end": 3.8},
        ], "style": {"font": "webstart", "size": 50, "y": 58}}
        def open_project(project):
            page.set_input_files("#projectFile", {"name": "test.json", "mimeType": "application/json",
                                                 "buffer": json.dumps(project).encode()})
            page.wait_for_timeout(140)
        def seek(time):
            page.evaluate("""time => new Promise(resolve => {
                const v = document.querySelector('#video');
                v.addEventListener('seeked', resolve, {once:true}); v.currentTime = time;
            })""", time)
        def save():
            with page.expect_download() as download:
                page.click("#saveProject")
            return json.loads(Path(download.value.path()).read_text())
        def caption():
            return page.locator(".subtitle-overlay").first
        def opacity():
            return float(caption().evaluate("node => getComputedStyle(node).opacity"))

        open_project(legacy)
        seek(.25)
        assert opacity() == 1
        page.click("#tab-style")
        for width in (1440, 390):
            page.set_viewport_size({"width": width, "height": 950})
            assert not page.locator("#stylePanel .more-style").evaluate("node => node.open")
            for selector in ("#styleStartEffect", "#styleEndEffect"):
                assert page.locator(selector).is_visible()
            page.check("#styleBox")
            assert page.locator("#boxOptions").is_visible()
            page.uncheck("#styleBox")
        page.set_viewport_size({"width": 1440, "height": 950})
        assert page.input_value("#styleStartEffect") == "none"
        assert page.input_value("#styleEndEffect") == "none"
        page.select_option("#styleEndEffect", "fade")
        page.select_option("#styleStartEffect", "fade")
        assert 0 < opacity() < .5
        seek(.8)
        assert opacity() == 1
        seek(1.75)
        assert 0 < opacity() < .5

        seek(2.15)
        page.click("#tab-selected")
        start = page.locator("#cueStartDuration")
        end = page.locator("#cueEndDuration")
        page.select_option("#cueEndEffect", "none")
        assert end.is_disabled()
        page.select_option("#cueEndEffect", "")
        start.fill("0.6")
        end.fill("1.4")
        changed = save()["blocks"][1]
        assert (changed["startDuration"], changed["endDuration"]) == (.6, .3)
        assert (changed["start"], changed["end"]) == (2.1, 3.8)
        page.click("#undo")
        assert page.locator("#cueEndAuto").get_attribute("aria-pressed") == "true"
        page.click("#redo")
        assert page.inner_text("#cueEndSeconds") == "0.30 s"
        page.select_option("#cueStartEffect", "rise")
        assert caption().evaluate("node => node.style.transform").startswith("translate")
        assert opacity() > .65
        saved = save()
        assert saved["style"]["startEffect"] == "fade"
        assert saved["style"]["endEffect"] == "fade"
        assert [cue.get("startEffect") for cue in saved["blocks"]] == [None, "rise"]
        assert [(c["start"], c["end"]) for c in saved["blocks"]] == [(0.2, 1.8), (2.1, 3.8)]
        page.click("#tab-style")
        page.select_option("#styleStartEffect", "pop")
        assert "scale(" in caption().evaluate("node => node.style.transform")
        assert [cue.get("startEffect") for cue in save()["blocks"]] == [None, None]
        page.click("#undo")
        assert page.input_value("#styleStartEffect") == "fade"
        assert [cue.get("startEffect") for cue in save()["blocks"]] == [None, "rise"]
        open_project(saved)
        page.click("#tab-selected")
        seek(2.16)
        assert page.input_value("#cueStartEffect") == "rise"
        assert abs(float(end.input_value()) - 1.4) < .001
        assert start.input_value() == "0.6"

        bad = dict(saved, style=dict(saved["style"], startEffect="#ffffff"),
                   blocks=[dict(cue, startEffect="constructor") for cue in saved["blocks"]])
        open_project(bad)
        assert save()["style"]["startEffect"] == "none"
        assert all("startEffect" not in cue for cue in save()["blocks"])
        open_project(saved)

        # Recheck the controls at mobile width.
        page.set_viewport_size({"width": 390, "height": 844})
        page.click("#tab-style")
        assert page.locator("#styleStartEffect").is_visible()
        page.select_option("#styleStartEffect", "pop")
        assert save()["style"]["startEffect"] == "pop"
        open_project(saved)
        page.set_viewport_size({"width": 1440, "height": 950})
        # Start-only effects keep the full Armenian layout throughout the reveal.
        page.click("#tab-selected")
        assert page.inner_text(".cue-effects h3") == "Effects"
        assert page.locator("#selectedClipNotice + .editor-footer #useGlobal").count() == 1
        for mode in ("typewriter", "wordReveal", "blurIn", "wipeIn", "softGlow", "tiltIn", "underlineDraw"):
            for prefix in ("cue", "style"):
                assert page.locator(f"#{prefix}StartEffect option[value={mode}]").count() == 1
                assert page.locator(f"#{prefix}EndEffect option[value={mode}]").count() == 0
            seek(2.15)
            page.select_option("#cueStartEffect", mode)
            surface = page.locator(".subtitle-overlay canvas").first
            bounds = surface.bounding_box()
            early = surface.evaluate("canvas => canvas.toDataURL()")
            seek(2.9)
            assert surface.bounding_box() == bounds
            assert surface.evaluate("canvas => canvas.toDataURL()") != early
            assert save()["blocks"][1]["startEffect"] == mode

        page.select_option("#cueStartEffect", "none")
        for mode in ("blurOut", "wipeOut", "letterErase"):
            for prefix in ("cue", "style"):
                assert page.locator(f"#{prefix}EndEffect option[value={mode}]").count() == 1
                assert page.locator(f"#{prefix}StartEffect option[value={mode}]").count() == 0
            seek(2.9)
            page.select_option("#cueEndEffect", mode)
            surface = page.locator(".subtitle-overlay canvas").first
            bounds = surface.bounding_box()
            steady = surface.evaluate("canvas => canvas.toDataURL()")
            seek(3.73)
            assert surface.bounding_box() == bounds
            assert surface.evaluate("canvas => canvas.toDataURL()") != steady
            assert save()["blocks"][1]["endEffect"] == mode

        # Shortening a line must never commit the other handle's temporary duration.
        for side, other, arrow in [("Start", "End", "ArrowLeft"), ("End", "Start", "ArrowRight")]:
            moved = side.lower() + "Duration"
            untouched = other.lower() + "Duration"
            for auto in (False, True):
                cue = {"id": "short", "text": "Test", "start": .1, "end": 1.1, moved: .36 if auto else .35}
                if not auto:
                    cue[untouched] = .35
                open_project({"lyrics": "Test", "blocks": [cue], "style": {"startEffect": "fade", "endEffect": "fade"}})
                seek(.2)
                page.click("#tab-selected")
                page.fill("#editEnd", "0.50")
                page.locator("#editEnd").blur()
                before = save()["blocks"][0]
                assert before["end"] == .5
                page.press(f"#cue{side}Duration", arrow)
                edited = save()
                after = edited["blocks"][0]
                assert after[moved] == (.31 if auto else .19)
                assert after.get(untouched) == cue.get(untouched)
                page.click("#undo")
                assert save()["blocks"][0] == before
                page.click("#redo")
                assert save()["blocks"][0] == after
                open_project(edited)
                page.fill("#editEnd", "1.10")
                page.locator("#editEnd").blur()
                assert page.inner_text(f"#cue{other}Seconds") == ("0.22 s" if auto else "0.35 s")
                assert page.get_attribute(f"#cue{other}Auto", "aria-pressed") == str(auto).lower()
        open_project(saved)
        if args.mp4:
            with page.expect_download(timeout=55000) as download:
                page.click("#exportVideo")
                page.wait_for_function("""() => /Done!|Export error|Export not started/.test(
                    document.querySelector('#status').textContent)""", timeout=50000)
                assert not errors, errors
            download.value.save_as(args.mp4)
            subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0",
                            "-show_entries", "stream=codec_name,nb_frames", str(args.mp4)], check=True)
        assert not errors, errors
        browser.close()
        print("PASS: legacy project, three effects, per-line override, global reset, Undo, reopen, validation, mobile" +
              (", MP4 download" if args.mp4 else ""))


if __name__ == "__main__":
    main()
