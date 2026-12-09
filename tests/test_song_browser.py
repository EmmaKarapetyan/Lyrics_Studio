"""Run the opt-in browser Song mode test against a static Lyrics Studio server."""
import argparse
import time
from pathlib import Path

def verify(browser, url, clip):
    from selenium.webdriver.common.by import By
    from selenium.webdriver.support.ui import WebDriverWait
    browser.get(url)
    find = lambda key: browser.find_element(By.ID, key)
    wait = WebDriverWait(browser, 60)
    find("media").send_keys(str(clip.resolve()))
    wait.until(lambda _: find("songDraft").is_displayed())
    original = browser.execute_script("return document.querySelector('video').currentSrc")
    find("lyrics").send_keys("Existing lyrics")
    assert not find("songDraft").is_displayed() and find("generate").is_enabled()
    browser.execute_script("lyrics.value='';lyrics.dispatchEvent(new Event('input',{bubbles:true}))")
    find("songDraft").click()
    find("songDraft").click()
    assert "cancelled" in find("status").text
    find("songDraft").click()
    previous = None
    for _ in range(1800):
        status = find("status").text
        if status != previous:
            print(time.strftime("%H:%M:%S"), ascii(status), flush=True)
            previous = status
        assert not status.startswith("Song mode:"), status
        if find("lyrics").get_attribute("value"):
            break
        time.sleep(2)
    draft = find("lyrics").get_attribute("value")
    assert any(0x561 <= ord(c) <= 0x586 for c in draft), draft
    assert find("generate").is_enabled() and not find("songDraft").is_displayed()
    assert not browser.find_elements(By.CSS_SELECTOR, "#blockList .block-text")
    assert browser.execute_script("return document.querySelector('video').currentSrc") == original
    print("PASS", ascii(draft), flush=True)
    return draft


if __name__ == "__main__":
    from selenium import webdriver
    from selenium.webdriver.chrome.service import Service
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", required=True)
    parser.add_argument("--driver", required=True)
    parser.add_argument("--clip", type=Path, required=True)
    args = parser.parse_args()
    options = webdriver.ChromeOptions()
    options.add_argument("--headless=new")
    with webdriver.Chrome(service=Service(args.driver), options=options) as browser:
        verify(browser, args.url, args.clip)
