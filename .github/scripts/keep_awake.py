"""
Keep DriveSight (the Tata Motors case study app) on Streamlit Community Cloud awake (it sleeps after 12 hours
without visitors).

Opens the app in a real browser, like a visitor. If it is asleep, presses "Yes, get this app back up!" and waits
until the app has loaded. Run by .github/workflows/keep_awake.yml every 4 hours; works only while the app is
PUBLIC (a private app sends visitors to a sign-in page, which this reports instead of passing).

    python .github/scripts/keep_awake.py https://tata-motors-analytics.streamlit.app/

Exit codes: 0 = the app is up (it was awake, or it was woken); 1 = it did not load; 2 = it is private.
BROWSER_CHANNEL picks the installed browser: chrome (GitHub's runners, the default) or msedge (Windows).
"""
import os
import sys

from playwright.sync_api import TimeoutError as PlaywrightTimeout
from playwright.sync_api import sync_playwright

LOADED_TEXT = "Executive Insights"            # the Tata app's first page, in its sidebar
WAKE_BUTTON = "Yes, get this app back up!"


def app_frame(page):
    """Streamlit Community Cloud shows the app inside a frame whose address contains /~/+/."""
    return next((f for f in page.frames if "/~/+/" in f.url), page.main_frame)


def loaded(page, seconds):
    try:
        app_frame(page).get_by_text(LOADED_TEXT).first.wait_for(timeout=seconds * 1000)
        return True
    except PlaywrightTimeout:
        return False


def main(url):
    with sync_playwright() as p:
        browser = p.chromium.launch(channel=os.getenv("BROWSER_CHANNEL", "chrome"))
        page = browser.new_page()
        page.goto(url, wait_until="domcontentloaded", timeout=120_000)
        page.wait_for_timeout(5_000)
        if "share.streamlit.io" in page.url or "/-/auth" in page.url or "/-/login" in page.url:
            print("The app is PRIVATE: visitors are sent to a sign-in page, so it cannot be kept awake. "
                  "Make it public in the app's Settings -> Sharing on share.streamlit.io.")
            return 2
        button = page.get_by_role("button", name=WAKE_BUTTON)
        if button.count():
            print("The app was asleep: pressing the wake-up button.")
            button.first.click()
            ok = loaded(page, 300)                    # starting up can take a few minutes
        else:
            ok = loaded(page, 180)
        print("The app is up." if ok else f"The app did not load (no '{LOADED_TEXT}' after waiting).")
        browser.close()
        return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "https://tata-motors-analytics.streamlit.app/"))
