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
    pairs += [("accent", "selected"), ("warn", "bg"), ("warn", "panel")] + [
        ("on-accent", fill) for fill in ("accent", "ok", "warn", "bad")
    ]
    low = {
        pair: round(_contrast(t[pair[0]], t[pair[1]]), 2) for pair in pairs if _contrast(t[pair[0]], t[pair[1]]) < 4.5
    }
    assert low == {}
    for tone in ("ok", "bad", "accent"):  # badges: the colour on its own tint
        assert _contrast(t[tone], _tint(t[tone], 0.15, t["panel"])) >= 4.5, tone
    assert _contrast(t["ink"], _tint(t["warn"], 0.15, t["panel"])) >= 4.5


@pytest.mark.parametrize("theme", THEMES)
def test_field_borders_and_chart_series_reach_three_to_one(theme):
    t = THEMES[theme]
    low = {
        n: round(_contrast(rgb, t["panel"]), 2)
        for n, rgb in t.items()
        if (n == "control" or n.startswith("chart-")) and _contrast(rgb, t["panel"]) < 3
    }
    assert low == {} and len([n for n in t if n.startswith("chart-")]) == 8


@pytest.mark.parametrize(
    "pattern, why",
    [
        (r"#[0-9a-fA-F]{6}\b", "a colour value; use a token"),
        (r"text-\[(?:[0-9]|1[01])(?:\.\d+)?px\]", "text below 12 px; use text-xs"),
        (r"\btext-white\b", "use text-on-accent"),
        (
            r"\b(?:bg|text|border)-(?:red|green|blue|indigo|amber|yellow|violet|purple|slate|gray|zinc|emerald|sky|orange|rose|teal)-\d+",
            "a colour outside the brand",
        ),
        (r"\b(?:bg-gradient|from-|via-)\w*-", "a gradient"),
    ],
)
def test_components_bring_no_look_of_their_own(pattern, why):
    found = [
        f"{f.name}:{i}"
        for f in SOURCES
        for i, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1)
        if re.search(pattern, line)
    ]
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


@pytest.mark.parametrize(
    "pattern, why",
    [
        (r'role="menu(?:item)?"', "a menu role promises arrow keys; use plain buttons"),
        (r'type="file"[^>]*className="hidden"', "a hidden file field cannot be reached by keyboard; use sr-only"),
        (r"<(?:div|span|li|p)\b[^>]*onClick=", "use a button"),
        (r"<(?:img|svg)\b(?![^>]*(?:alt=|aria-))", "a picture needs alt text or aria-hidden"),
    ],
)
def test_components_work_without_a_mouse(pattern, why):
    # whole text, not lines: a formatter (X-17) may put one element's attributes on several lines
    found = [
        f"{f.name}:{text.count(chr(10), 0, m.start()) + 1}"
        for f in SOURCES
        for text in [f.read_text(encoding="utf-8")]
        for m in re.finditer(pattern, text)
    ]
    assert found == [], why


def test_people_read_the_product_name_from_one_place():
    files = [*SOURCES, *(WEB / "src").rglob("*.ts"), WEB / "index.html"]
    said = [
        f"{f.name}: {line.strip()[:80]}"
        for f in files
        for line in f.read_text(encoding="utf-8").splitlines()
        if re.search(r"(?<!X-)Lighthouse", line) and not line.strip().startswith(("//", "*", "/*"))
    ]
    assert said == []


# ---------------------------------------------------- actions on one thing, and what they ask first (X-46)
ACTIONS = r"(?:Edit|Share|Clone|Copy to|Retire|Archive|Delete|Remove|Revoke)"
API_TS = (WEB / "src" / "api.ts").read_text(encoding="utf-8")


def test_actions_on_one_thing_are_icon_buttons():
    """Edit, share, clone, retire, archive, delete, remove and revoke: ``IconButton`` with a name, never a text button
    of its own. The words stay on the buttons inside a dialog: its submit and its confirmation (``btn.reject``)."""
    found = []
    for f in SOURCES:
        for button in re.findall(r"<button\b(?:(?!</button>).)*</button>", f.read_text(encoding="utf-8"), re.S):
            text = re.sub(r"\s+", " ", button)
            dialog = "btn.reject" in text or (
                f.name == "PromptSharing.tsx" and re.search(r"Share</button>|Clone prompt</button>", text)
            )
            if not dialog and (
                re.search(rf"> ?{ACTIONS}\b[^<{{]*</button>", text) or re.search(r"<(?:Pencil|Archive|Trash2)\b", text)
            ):
                found.append(f"{f.name}: {text[-90:]}")
    assert found == [], "use IconButton (ui.tsx)"


def _inside_on_confirm(text: str, pos: int) -> bool:
    """Does ``pos`` lie inside the braces of an ``onConfirm={...}`` handler? Braces are matched forward from each
    ``onConfirm={``, so a call in a neighbouring prop (``onDone={...}``) is not covered by the handler before it."""
    for start in (m.end() - 1 for m in re.finditer(r"onConfirm=\{", text)):
        if start >= pos:
            break
        depth = 0
        for i in range(start, len(text)):
            depth += (text[i] == "{") - (text[i] == "}")
            if depth == 0:
                if i > pos:
                    return True
                break
    return False


def test_the_ask_first_check_reads_the_confirm_handler_not_its_neighbourhood():
    handler = "<ConfirmDialog onConfirm={() => access.removePerson(1).then(() => { done(); })} onDone={() => X} />"
    assert _inside_on_confirm(handler, handler.index("removePerson"))
    assert _inside_on_confirm(handler, handler.index("done()"))
    assert not _inside_on_confirm(handler, handler.index("X"))  # the next prop is not the handler
    other = "<ConfirmDialog onConfirm={() => run()} onDone={() => access.removePerson(1)} />"
    assert not _inside_on_confirm(other, other.index("removePerson"))
    assert not _inside_on_confirm("<button onClick={() => access.removePerson(1)}>", 30)
    split = "<ConfirmDialog\n  onConfirm={() =>\n    access.removePerson(1)\n  }\n/>"
    assert _inside_on_confirm(split, split.index("removePerson"))


def test_retiring_deleting_and_revoking_ask_first():
    """Every call that retires, archives, deletes, revokes or moves a person (UM4) sits in the ``onConfirm`` of a
    ``ConfirmDialog``."""
    calls = re.findall(
        r"^  (\w+): [^\n]*(?:\n(?!  \w+: )[^\n]*)*?(?:method: \"DELETE\"|/(?:retire|archive)`)", API_TS, re.M
    )
    assert {
        "retirePrompt",
        "retireVersions",
        "retireAgent",
        "retireModel",
        "retireUseCase",
        "archiveConfiguration",
        "deleteSession",
        "stopSharing",
        "revoke",
        "removeMapping",
        "removeGatewayKey",
        "resetGatewayConnection",
    } <= set(calls)
    own_dialog = {
        ("RetireVersionsDialog.tsx", "retirePrompt"),
        ("RetireVersionsDialog.tsx", "retireVersions"),  # with useImpact
        ("GatewayConnection.tsx", "resetGatewayConnection"),  # onConfirm={() => run("reset")}
    }
    # Read as text, not lines: a formatter (X-17) may break a call away from its ``onConfirm=``. The call asks first
    # when it stands inside the braces of an ``onConfirm={...}`` handler.
    found = []
    for f in SOURCES:
        text = f.read_text(encoding="utf-8")
        for m in re.finditer(r"\b(?:api|access)\.(\w+)\(", text):
            name, call = m.group(1), text[m.start() : m.start() + 240]
            asks = (
                name in calls
                or name == "movePerson"
                or (name == "setOrgStatus" and "suspended" in call)
                or (name == "decideScorer" and '"retired"' in call)
            )
            if asks and not _inside_on_confirm(text, m.start()) and (f.name, name) not in own_dialog:
                found.append(f"{f.name}:{text.count(chr(10), 0, m.start()) + 1} {name}")
        for m in re.finditer(r"\b(?:window\.)?confirm\(", text):
            found.append(
                f"{f.name}:{text.count(chr(10), 0, m.start()) + 1} the browser's own question; use ConfirmDialog"
            )
    assert found == []
    assert "useImpact(" in (WEB / "src/components/registry/RetireVersionsDialog.tsx").read_text(encoding="utf-8")


def test_the_server_says_what_depends_on_a_thing_before_it_goes():
    """A route that retires, archives, deletes or revokes has ``GET <thing>/impact``, or is listed here with the reason."""
    from lighthouse_poc.api.permissions import ROUTES

    nothing_depends_on_it = {
        "/api/cache": "saved answers are made again when needed",
        "/api/sessions/{session_id}": "a conversation is used by nothing else",
        "/api/prompts/{name}/shares/{share_id}": "ends one person's access; the dialog says so",
        "/api/access/orgs/{org_id}/mappings/{mapping_id}": "works at the next sign-in; the dialog says so",
        "/api/agents/marketplace/{agent_id}/gateway-key": "the dialog says which programs stop",
        "/api/platform/gateway/connection": "the dialog says what is used instead",
        "/api/usecases/{name}/configurations/{config_id}/archive": "the page already has its runs",
    }
    missing = []
    for method, path in ROUTES:
        if method != "DELETE" and not re.search(r"/(?:retire|archive|revoke)$", path):
            continue
        thing = re.sub(r"(?:/versions)?/(?:retire|archive|revoke)$", "", path)
        if path not in nothing_depends_on_it and ("GET", f"{thing}/impact") not in ROUTES:
            missing.append(f"{method} {path}")
    assert missing == []


def test_tables_name_their_actions_column_and_open_is_one_icon():
    """X-48: the Actions column is named for everyone; open and MLflow are the shared icons, never text in a row."""
    found = []
    for f in SOURCES:
        text = f.read_text(encoding="utf-8")
        for pattern, why in (
            (r'sr-only">Actions<', "a hidden Actions heading"),
            (r"(?:Open|View) →", "a text link to open"),
            (
                r">\s*(?:View|View details|Open|Open version|Open run|Open to publish)\s*</button>",
                "a text button to open",
            ),
            (r"MLflow <ExternalLink", "a text link to MLflow"),
        ):
            found += [f"{f.name}: {why}" for _ in re.findall(pattern, text)]
    found.remove(
        "Access.tsx: a text button to open"
    )  # "View details" of an error notice (ADR-023): a named step, not a row
    assert found == [], "use OpenButton / MlflowLink (ui.tsx) and a visible Actions heading"
