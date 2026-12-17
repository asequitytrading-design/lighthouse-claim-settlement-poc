"""The brand and accessibility rules a machine can check (docs/brand-guidelines.md, ADR-035)."""
import re
from pathlib import Path

import pytest

WEB = Path(__file__).resolve().parents[1] / "apps" / "lighthouse_demo" / "web"
SOURCES = sorted((WEB / "src").rglob("*.tsx"))
CSS = (WEB / "src" / "index.css").read_text(encoding="utf-8")


def _tokens(selector: str) -> dict[str, tuple[int, ...]]:
    block = re.search(rf"^{re.escape(selector)} \{{(.*?)^\}}", CSS, re.S | re.M).group(1)
    return {name: tuple(map(int, rgb.split())) for name, rgb in re.findall(r"--([\w-]+): (\d+ \d+ \d+);", block)}


THEMES = {"light": _tokens(":root"), "dark": _tokens(".dark")}
HERO = _tokens(".hero")                                       # the banner of Home, the same in both themes


def _luminance(rgb) -> float:
    r, g, b = (c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in (v / 255 for v in rgb))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _contrast(a, b) -> float:
    high, low = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def _tint(color, share: float, on) -> tuple[float, ...]:
    return tuple(c * share + o * (1 - share) for c, o in zip(color, on, strict=True))


@pytest.mark.parametrize("theme", THEMES)
def test_text_colours_reach_aa(theme):
    t = THEMES[theme]
    pairs = [(name, ground) for name in ("ink", "muted", "accent", "ok", "bad") for ground in ("bg", "panel", "sunken")]
    pairs += [("accent", "selected"), ("warn", "bg"), ("warn", "panel")] + [("on-accent", fill) for fill in ("accent", "ok", "warn", "bad")]
    low = {pair: round(_contrast(t[pair[0]], t[pair[1]]), 2) for pair in pairs if _contrast(t[pair[0]], t[pair[1]]) < 4.5}
    assert low == {}
    for tone in ("ok", "bad", "accent"):                       # badges: the colour on its own tint
        assert _contrast(t[tone], _tint(t[tone], 0.15, t["panel"])) >= 4.5, tone
    assert _contrast(t["ink"], _tint(t["warn"], 0.15, t["panel"])) >= 4.5


def test_the_home_banner_is_readable():
    for text in ("ink", "muted", "accent"):
        assert all(_contrast(HERO[text], HERO[ground]) >= 4.5 for ground in ("bg", "sunken")), text
    assert _contrast(HERO["on-accent"], HERO["accent"]) >= 4.5 and _contrast(HERO["rule"], HERO["bg"]) >= 3


@pytest.mark.parametrize("theme", THEMES)
def test_field_borders_and_chart_series_reach_three_to_one(theme):
    t = THEMES[theme]
    low = {n: round(_contrast(rgb, t["panel"]), 2) for n, rgb in t.items() if (n == "control" or n.startswith("chart-")) and _contrast(rgb, t["panel"]) < 3}
    assert low == {} and len([n for n in t if n.startswith("chart-")]) == 8


@pytest.mark.parametrize("pattern, why", [
    (r"#[0-9a-fA-F]{6}\b", "a colour value; use a token"),
    (r"text-\[(?:[0-9]|1[01])(?:\.\d+)?px\]", "text below 12 px; use text-xs"),
    (r"\btext-white\b", "use text-on-accent"),
    (r"\b(?:bg|text|border)-(?:red|green|blue|indigo|amber|yellow|violet|purple|slate|gray|zinc|emerald|sky|orange|rose|teal)-\d+", "a colour outside the brand"),
    (r"\b(?:bg-gradient|from-|via-)\w*-", "a gradient"),
])
def test_components_bring_no_look_of_their_own(pattern, why):
    found = [f"{f.name}:{i}" for f in SOURCES for i, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1) if re.search(pattern, line)]
    assert found == [], why


def test_the_font_comes_with_the_app():
    assert "fonts.g" not in (WEB / "index.html").read_text(encoding="utf-8") + CSS
    assert "@fontsource-variable/open-sans" in (WEB / "package.json").read_text(encoding="utf-8")


def test_a_table_row_that_opens_something_has_a_button_for_the_keyboard():
    missing = []
    for f in SOURCES:
        for row in re.split(r"(?=<tr\b)", f.read_text(encoding="utf-8"))[1:]:
            if re.match(r"<tr\b[^\n]*?onClick=", row) and "RowButton" not in row:
                missing.append(f"{f.name}: {row[:80]}")
    assert missing == []


@pytest.mark.parametrize("pattern, why", [
    (r'role="menu(?:item)?"', "a menu role promises arrow keys; use plain buttons"),
    (r'type="file"[^>]*className="hidden"', "a hidden file field cannot be reached by keyboard; use sr-only"),
    (r"<(?:div|span|li|p)\b[^>]*onClick=", "use a button"),
    (r"<(?:img|svg)\b(?![^>]*(?:alt=|aria-))", "a picture needs alt text or aria-hidden"),
])
def test_components_work_without_a_mouse(pattern, why):
    found = [f"{f.name}:{i}" for f in SOURCES for i, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1) if re.search(pattern, line)]
    assert found == [], why


def test_people_read_the_product_name_from_one_place():
    files = [*SOURCES, *(WEB / "src").rglob("*.ts"), WEB / "index.html"]
    said = [f"{f.name}: {line.strip()[:80]}" for f in files for line in f.read_text(encoding="utf-8").splitlines()
            if re.search(r"(?<!X-)Lighthouse", line) and not line.strip().startswith(("//", "*", "/*"))]
    assert said == []
