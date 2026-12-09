"""Opt-in real Chrome + CPU companion smoke test. See companion/README.md."""
import argparse
import json
from http.server import ThreadingHTTPServer
from pathlib import Path
import sys
import tempfile
import threading
import time


def main():
    from selenium import webdriver
    from selenium.webdriver.chrome.service import Service
    from selenium.webdriver.common.by import By
    from selenium.webdriver.support.ui import WebDriverWait

    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "companion"))
    from serve import Handler
    parser = argparse.ArgumentParser()
    for key in ("models", "cli", "driver", "clip"):
        parser.add_argument("--"+key, type=Path, required=True)
    parser.add_argument("--preflight", action="store_true")
    parser.add_argument("--recorded-draft", type=Path,
                        help="Replay a saved native transcript to check editor integration without repeating inference.")
    parser.add_argument("--save-result", type=Path, help="Save the native worker response and stage timings.")
    args = parser.parse_args()
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.jobs, server.lock, server.args = {}, threading.Lock(), args
    threading.Thread(target=server.serve_forever, daemon=True).start()
    options = webdriver.ChromeOptions()
    options.add_argument("--headless=new")
    options.add_argument("--autoplay-policy=no-user-gesture-required")
    try:
        with webdriver.Chrome(service=Service(str(args.driver.resolve())), options=options) as browser:
            browser.get(f"http://127.0.0.1:{server.server_port}/")
            wait = WebDriverWait(browser, 90)
            find = lambda name: browser.find_element(By.ID, name)
            find("media").send_keys(str(args.clip.resolve()))
            wait.until(lambda _: find("songDraft").is_displayed())
            original = browser.execute_script("return document.querySelector('video').currentSrc")
            find("lyrics").send_keys("Existing lyrics")
            assert not find("songDraft").is_displayed() and find("generate").is_enabled()
            browser.execute_script("lyrics.value=''; lyrics.dispatchEvent(new Event('input',{bubbles:true}))")
            models = args.models
            with tempfile.TemporaryDirectory() as missing:
                args.models = Path(missing)
                find("songDraft").click()
                wait.until(lambda _: find("status").text.startswith("Song mode:"))
                assert not find("lyrics").get_attribute("value")
            args.models = models
            find("songDraft").click()
            wait.until(lambda _: bool(server.jobs))
            find("songDraft").click()
            wait.until(lambda _: "cancelled" in find("status").text)
            wait.until(lambda _: not server.jobs)
            assert not find("lyrics").get_attribute("value")
            print("PASS visibility, pasted lyrics, missing model and cancellation.", flush=True)
            if args.preflight:
                return
            recorded = None
            if args.save_result and args.recorded_draft:
                parser.error("--save-result requires live inference")
            if args.recorded_draft:
                recorded = args.recorded_draft.read_text(encoding="utf8")
                browser.execute_script("""
                    const raw = arguments[0], original = window.fetch;
                    window.fetch = (url, opts) => String(url).startsWith('/song-job/') && opts?.method === 'POST'
                      ? Promise.resolve(new Response(JSON.stringify({text:raw}) + '\\n'))
                      : original(url, opts);
                """, recorded)
            elif args.save_result:
                browser.execute_script("""
                    const original = window.fetch;
                    window.fetch = async (...args) => {
                      const response = await original(...args);
                      if (String(args[0]).startsWith('/song-job/') && args[1]?.method === 'POST')
                        response.clone().text().then(s => window.songTestResult = JSON.parse(s.trim().split('\\n').pop()));
                      return response;
                    };
                """)
            find("songDraft").click()
            WebDriverWait(browser, 3600, poll_frequency=3).until(lambda _: find("lyrics").get_attribute("value") or
                                               find("status").text.startswith("Song mode:"))
            draft = find("lyrics").get_attribute("value")
            assert draft.strip(), find("status").text
            if recorded is not None:
                assert draft == recorded
            if args.save_result:
                result = wait.until(lambda _: browser.execute_script("return window.songTestResult || null"))
                assert draft == result["text"].replace("\r\n", "\n")
                args.save_result.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf8")
            assert not find("songDraft").is_displayed()
            assert find("generate").is_enabled()
            assert not browser.find_elements(By.CSS_SELECTOR, "#blockList .block-text")
            assert browser.execute_script("return document.querySelector('video').currentSrc") == original
            browser.execute_script("document.querySelector('video').play()")
            wait.until(lambda _: browser.execute_script("return document.querySelector('video').currentTime") > 0)
            print("PASS draft writeback, original-source playback and manual timing availability.", flush=True)
            find("generate").click()
            WebDriverWait(browser, 1200, poll_frequency=3).until(lambda _: find("generate").is_enabled())
            assert find("status").text.startswith("Timed "), find("status").text
            assert browser.find_elements(By.CSS_SELECTOR, "#blockList .block-text")
            print("PASS explicit Time with AI aligned the draft.", flush=True)
    finally:
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    main()
