"""The app's shared helpers: number formatting, colour contrast of the page themes, chart motion keys."""
import plotly.graph_objects as go
import pytest

import common as c


def luminance(hex_color):
    rgb = [int(hex_color.lstrip("#")[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    lin = [v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4 for v in rgb]
    return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]


def contrast(a, b):
    la, lb = sorted((luminance(a), luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def mix(a, b, t):
    a, b = a.lstrip("#"), b.lstrip("#")
    return "#" + "".join(f"{round(int(a[i:i + 2], 16) * (1 - t) + int(b[i:i + 2], 16) * t):02x}" for i in (0, 2, 4))


@pytest.mark.parametrize("value, expected", [
    (4_188_103, "$4.19M"), (48_812, "$48.8K"), (541.44, "$541"), (2.39, "$2.39"), (-99_100, "−$99.1K"),
    (None, "—"),
])
def test_money(value, expected):
    assert c.fmt_money(value, "$") == expected


@pytest.mark.parametrize("value, expected", [(1_440_218, "1.44M"), (140_869, "140.9K"), (68_057, "68,057")])
def test_compact(value, expected):
    assert c.fmt_compact(value) == expected


@pytest.mark.parametrize("value, expected", [(833.6, "834"), (19_240.6, "19,241"), (245, "245"), (None, "—")])
def test_whole_numbers_round_rather_than_cut_off(value, expected):
    assert c.fmt_int(value) == expected


def test_dollar_signs_are_escaped_for_markdown():
    assert c.esc("$5 to $6") == "\\$5 to \\$6"


@pytest.mark.parametrize("theme", sorted(c.THEMES))
def test_theme_text_stays_readable(theme):
    t = c.THEMES[theme]
    for stop in t["stops"]:                                  # white banner text, also on the glass chips
        assert contrast("#ffffff", stop) >= 4.5, stop
        assert contrast("#ffffff", mix(stop, "#ffffff", 0.16)) >= 4.5, stop
    assert contrast(t["accent"], "#ffffff") >= 4.5          # accent text on cards
    assert contrast(t["accent"], t["soft"]) >= 4.5          # accent text on its tint
    assert contrast("#ffffff", t["deep"]) >= 4.5            # button gradient end
    assert contrast("#ffffff", t["accent2"]) >= 3           # white icons on the gradient


@pytest.mark.parametrize("fig, motion", [
    (go.Figure(go.Bar(x=["a", "b"], y=[1, 2])), "barsv"),
    (go.Figure(go.Bar(x=[1, 2], y=["a", "b"], orientation="h")), "barsh"),
    (go.Figure(go.Bar(x=[-1, -2], y=["a", "b"], orientation="h")), "barsn"),
    (go.Figure(go.Bar(x=[-1, 2], y=["a", "b"], orientation="h")), "fade"),
    (go.Figure(go.Scatter(x=[1, 2], y=[1, 2], mode="lines")), "lines"),
    (go.Figure(go.Scatter(x=[1, 2], y=[1, 2], mode="markers")), "dots"),
])
def test_chart_motion(fig, motion):
    assert c.chart_motion(fig) == motion


def test_ring_and_status_bar_markup():
    ring = c.ring(0.95, "95%", "19 of 20 passed", c.GOOD, "#dcf3dc")
    assert "--p: 95.0" in ring and 'role="img"' in ring
    bar = c.status_bar([("ready", 6, c.GOOD), ("limited", 3, c.WARNING), ("blocked", 0, c.CRITICAL)])
    assert "6</b> ready" in bar and "blocked" not in bar      # empty parts are left out
