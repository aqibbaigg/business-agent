"""The app's stylesheet and motion script reach the browser through st.html. Its sanitizer (DOMPurify)
silently DELETES a whole style or script element whose text contains "<" followed by a letter, "/" or "!"
(even inside a comment) — the page then loses all its styling with no error anywhere."""
import re

import pytest

from conftest import ROOT

APP = ROOT / "app"
TRIGGER = re.compile(r"<[/A-Za-z0-9_!]")


@pytest.mark.parametrize("name", ["style.css", "fx.js"])
def test_no_text_the_sanitizer_would_drop(name):
    text = (APP / name).read_text(encoding="utf-8")
    hits = [f"line {i}: {line.strip()[:70]}" for i, line in enumerate(text.splitlines(), 1) if TRIGGER.search(line)]
    assert not hits, f"st.html would drop {name} entirely (escape '<' as \\3c in CSS): {hits}"


def test_css_braces_balance():
    css = re.sub(r"/\*.*?\*/", "", (APP / "style.css").read_text(encoding="utf-8"), flags=re.S)
    assert css.count("{") == css.count("}")


def test_motion_script_runs_once_and_never_rewrites_streamlit_content():
    js = (APP / "fx.js").read_text(encoding="utf-8")
    assert "window.__baFx" in js                       # one install per browser tab
    assert "innerHTML" not in js                       # only data-ba-* attributes and CSS variables
    assert not re.search(r"\.textContent\s*=[^=]", js)
    assert "prefers-reduced-motion" in js
