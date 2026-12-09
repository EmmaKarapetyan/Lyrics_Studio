"""Repeat the clean-profile browser check against a static HTTPS staging origin."""
import argparse
import json
from pathlib import Path

from selenium import webdriver
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url")
    parser.add_argument("driver", type=Path)
    parser.add_argument("mp3", type=Path)
    parser.add_argument("video", type=Path)
    parser.add_argument("--result", type=Path, required=True)
    args = parser.parse_args()
    options = webdriver.ChromeOptions()
    options.add_argument("--headless=new")
    with webdriver.Chrome(service=Service(str(args.driver.resolve())), options=options) as browser:
        browser.get(args.url)
        assert browser.execute_script("return crossOriginIsolated"), "Missing isolation headers"
        assert not browser.execute_script(
            "return performance.getEntriesByType('resource').some(r => r.name.includes('/assets/'))")
        find = lambda name: browser.find_element(By.ID, name)
        browser.execute_script("""
            window.steps = [];
            let cancelFirstDownload = true;
            const status = document.querySelector('#status');
            new MutationObserver(() => {
                steps.push({milliseconds:performance.now(), status:status.textContent});
                if (cancelFirstDownload && status.textContent.includes('Downloading')) {
                    cancelFirstDownload = false;
                    document.querySelector('#cancel').click();
                }
            }).observe(status, {childList:true});
        """)
        find("media").send_keys(str(args.mp3.resolve()))
        find("create").click()
        WebDriverWait(browser, 120).until(lambda _: find("status").text == "Cancelled.")
        find("media").send_keys(str(args.video.resolve()))
        find("create").click()
        WebDriverWait(browser, 3600, poll_frequency=2).until(lambda _: find("create").is_enabled())
        report = dict(chrome=browser.capabilities["browserVersion"], status=find("status").text,
                      draft=find("draft").get_attribute("value"), steps=browser.execute_script("return steps"))
        args.result.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf8")
        print(report["status"])
        if not report["draft"].strip():
            raise SystemExit(1)
