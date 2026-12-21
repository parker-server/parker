import re
from pathlib import Path
from typing import Any, Optional

import pytest

from app.core.themes import ACCENTS, DEFAULT_ACCENT, DEFAULT_THEME, THEMES, resolve_appearance

ROOT = Path(__file__).resolve().parents[2]
THEMES_CSS = ROOT / "static" / "css" / "themes.css"
# Steps base.html maps Tailwind's gray and blue scales onto.
TAILWIND_STEPS = (50, 100, 200, 300, 400, 500, 600, 700, 800, 900, 950)
THEME_VARIABLES = {
    *(f"gray-{step}" for step in TAILWIND_STEPS),
    "gray-650",
    "gray-750",
    "backdrop-base-top",
    "backdrop-base-bottom",
    "backdrop-overlay",
    "backdrop-image-opacity",
    "backdrop-image-brightness",
    "backdrop-image-tone",
    "backdrop-overlay-strength",
    "backdrop-blend",
    "white",
}
ACCENT_VARIABLES = {f"accent-{step}" for step in TAILWIND_STEPS}
THEME_VARIABLE_USE = re.compile(r"var\(--((?:gray|accent|backdrop)-[a-z0-9-]+|white)\)")
HUE_USE = re.compile(
    r"(?:bg|text|border|ring|from|via|to|fill|stroke|divide|accent|decoration|shadow|outline|placeholder)"
    r"-([a-z]+(?:-fixed)?)-(?:50|[1-9]00|950)\b"
)
SOLID_COLOR = re.compile(r"(?<![\w:-])(?:bg|from)-(?!gray-)[a-z]+(?:-fixed)?-[567]00(?![\w/-])")
PLAIN_WHITE_TEXT = re.compile(r"(?<![\w:-])text-white(?![\w-])")
WHITE = (255, 255, 255)
AA_TEXT = 4.5


def _blocks(attribute: str, theme: Optional[str] = None) -> dict[str, dict[str, Any]]:
    """Variables per `[data-<attribute>="name"]` block in themes.css.

    Accents come in a version for every theme and, for some themes, one of their own;
    `theme` picks those.
    """
    css = THEMES_CSS.read_text(encoding="utf-8")
    blocks: dict[str, dict[str, Any]] = {}
    for selectors, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css):
        values = {
            # RGB channels as a tuple; anything else (a multiplier, a filter) as written.
            name: tuple(int(part) for part in value.split()) if re.fullmatch(r"[\d ]+", value) else value
            for name, value in re.findall(r"--([a-z0-9-]+)\s*:\s*([^;]+);", body)
        }
        for selector in selectors.split(","):
            names = dict(re.findall(r'\[data-(theme|accent)="([a-z]+)"\]', selector))
            if attribute in names and names.get("theme" if attribute == "accent" else "accent") == theme:
                blocks[names[attribute]] = values
    return blocks


def _accent(theme: Optional[str], accent: str) -> dict[str, Any]:
    """The accent's colors as shown on `theme`."""
    return _blocks("accent", theme).get(accent) or _blocks("accent")[accent]


def _themed_hues() -> set[str]:
    """Hues base.html lets a theme change."""
    base = (ROOT / "app" / "templates" / "base.html").read_text(encoding="utf-8")
    listed = re.search(r"const hues = \[(.*?)\];", base, re.S)
    assert listed
    return set(re.findall(r"'([a-z]+)'", listed.group(1))) | {"gray", "blue", "blue-fixed"}


def _luminance(rgb: tuple[int, int, int]) -> float:
    def channel(value: int) -> float:
        value /= 255
        return value / 12.92 if value <= 0.03928 else ((value + 0.055) / 1.055) ** 2.4

    red, green, blue = rgb
    return 0.2126 * channel(red) + 0.7152 * channel(green) + 0.0722 * channel(blue)


def _contrast(first: tuple[int, int, int], second: tuple[int, int, int]) -> float:
    lighter, darker = sorted((_luminance(first), _luminance(second)), reverse=True)
    return (lighter + 0.05) / (darker + 0.05)


def _at_least_as_readable(ratio: float, default_ratio: float) -> bool:
    # A new palette may not be harder to read than the default, unless it still meets WCAG AA.
    return ratio >= min(AA_TEXT, default_ratio) - 0.01


def test_css_has_a_block_for_every_theme_and_accent():
    assert set(_blocks("theme")) == set(THEMES)
    assert set(_blocks("accent")) == set(ACCENTS)
    # Light turns the accents around, so it needs its own version of every one.
    assert set(_blocks("accent", "light")) == set(ACCENTS)
    assert {theme for theme in THEMES if _blocks("accent", theme)} == {"light"}


@pytest.mark.parametrize("theme", THEMES)
def test_every_theme_sets_every_variable(theme):
    variables = set(_blocks("theme")[theme])
    hue_steps = {f"{hue}-{step}" for hue in _themed_hues() - {"gray", "blue"} for step in TAILWIND_STEPS}

    assert THEME_VARIABLES <= variables
    # Anything else must be a whole hue base.html lets a theme change.
    extra_hues = {name.rsplit("-", 1)[0] for name in variables - THEME_VARIABLES}
    assert variables - THEME_VARIABLES <= hue_steps
    assert {f"{hue}-{step}" for hue in extra_hues for step in TAILWIND_STEPS} <= variables


@pytest.mark.parametrize("theme", [None, "light"])
@pytest.mark.parametrize("accent", ACCENTS)
def test_every_accent_sets_every_step(accent, theme):
    assert set(_accent(theme, accent)) == ACCENT_VARIABLES


def test_every_theme_variable_used_is_defined():
    defined = THEME_VARIABLES | ACCENT_VARIABLES
    sources = [*(ROOT / "static" / "css").glob("*.css"), *(ROOT / "app" / "templates").rglob("*.html")]
    used: dict[str, set[str]] = {}
    for path in sources:
        for name in THEME_VARIABLE_USE.findall(path.read_text(encoding="utf-8")):
            used.setdefault(name, set()).add(path.relative_to(ROOT).as_posix())

    assert used, "expected stylesheets and templates to use theme variables"
    undefined = {name: sorted(paths) for name, paths in used.items() if name not in defined}
    assert undefined == {}


def _themed_sources() -> list[Path]:
    """Templates and scripts that follow the theme: not the reader, and not the standalone login page."""
    templates = ROOT / "app" / "templates"
    return [
        path
        for path in [*templates.rglob("*.html"), *(ROOT / "static" / "js").rglob("*.js")]
        if path != templates / "login_full.html" and path != templates / "reader.html" and templates / "reader" not in path.parents
    ]


def test_every_hue_used_can_be_changed_by_a_theme():
    themed = _themed_hues()
    used: dict[str, str] = {}
    for path in _themed_sources():
        for hue in HUE_USE.findall(path.read_text(encoding="utf-8")):
            used[hue] = path.relative_to(ROOT).as_posix()

    assert {hue: path for hue, path in used.items() if hue not in themed} == {}


def test_text_on_solid_colors_stays_white_in_every_theme():
    # `text-white` follows the theme, so a light theme would turn it dark on a colored button.
    offenders = []
    for path in _themed_sources():
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            for classes in re.findall(r"\"([^\"]*)\"|'([^']*)'", line):
                if any(SOLID_COLOR.search(part) and PLAIN_WHITE_TEXT.search(part) for part in _class_lists(*classes)):
                    offenders.append(f"{path.relative_to(ROOT).as_posix()}:{number}")

    assert offenders == [], "use text-white-fixed on solid colors"


def _class_lists(double_quoted: str, single_quoted: str) -> list[str]:
    """An Alpine `:class` holds one class list per inner quoted string; a plain `class` is one list."""
    return re.findall(r"'([^']*)'", double_quoted) or [double_quoted or single_quoted]


# Body text, secondary text and muted labels on page, card and input backgrounds.
TEXT_PAIRS = [(text, background) for text in (100, 200, 300, 400) for background in (700, 800, 900, 950)]


@pytest.mark.parametrize("theme", THEMES)
def test_theme_text_is_as_readable_as_default(theme):
    default, palette = _blocks("theme")[DEFAULT_THEME], _blocks("theme")[theme]
    for text, background in TEXT_PAIRS:
        ratio = _contrast(palette[f"gray-{text}"], palette[f"gray-{background}"])
        default_ratio = _contrast(default[f"gray-{text}"], default[f"gray-{background}"])
        assert _at_least_as_readable(ratio, default_ratio), (text, background, round(ratio, 2))


@pytest.mark.parametrize("accent", ACCENTS)
@pytest.mark.parametrize("theme", THEMES)
def test_accent_buttons_are_as_readable_as_default(theme, accent):
    # White text on accent buttons: bg-blue-500 / -600 / -700.
    default, palette = _blocks("accent")[DEFAULT_ACCENT], _accent(theme, accent)
    for step in (500, 600, 700):
        ratio = _contrast(WHITE, palette[f"accent-{step}"])
        default_ratio = _contrast(WHITE, default[f"accent-{step}"])
        assert _at_least_as_readable(ratio, default_ratio), (step, round(ratio, 2))


@pytest.mark.parametrize("accent", ACCENTS)
@pytest.mark.parametrize("theme", THEMES)
def test_accent_text_is_as_readable_as_default_on_every_theme(theme, accent):
    # Accent text (text-blue-300 / -400) on cards and the page.
    default_gray, default_accent = _blocks("theme")[DEFAULT_THEME], _blocks("accent")[DEFAULT_ACCENT]
    gray, palette = _blocks("theme")[theme], _accent(theme, accent)
    for step in (300, 400):
        for background in (800, 900):
            ratio = _contrast(palette[f"accent-{step}"], gray[f"gray-{background}"])
            default_ratio = _contrast(default_accent[f"accent-{step}"], default_gray[f"gray-{background}"])
            assert _at_least_as_readable(ratio, default_ratio), (step, background, round(ratio, 2))


@pytest.mark.parametrize("theme", [theme for theme in THEMES if _blocks("theme")[theme].keys() > THEME_VARIABLES])
def test_hue_text_meets_wcag_aa_on_themes_that_change_hues(theme):
    # Colored text (text-red-200 / -300 / -400 and so on) on cards and the page.
    palette = _blocks("theme")[theme]
    hues = {name.rsplit("-", 1)[0] for name in palette.keys() - THEME_VARIABLES}
    low = [
        (hue, step, background, round(ratio, 2))
        for hue in sorted(hues)
        for step in (200, 300, 400)
        for background in (800, 900)
        if (ratio := _contrast(palette[f"{hue}-{step}"], palette[f"gray-{background}"])) < AA_TEXT
    ]

    assert hues
    assert low == []


def test_resolve_appearance_prefers_the_users_pick():
    resolved = resolve_appearance(
        {"theme": "noir", "accent": "cyan"},
        user_themes_enabled=True,
        default_theme="midnight",
        default_accent="violet",
    )

    assert resolved == {"theme": "noir", "accent": "cyan"}


def test_resolve_appearance_falls_back_to_server_defaults():
    partial = resolve_appearance(
        {"accent": "cyan"}, user_themes_enabled=True, default_theme="midnight", default_accent="violet"
    )
    turned_off = resolve_appearance(
        {"theme": "noir", "accent": "cyan"}, user_themes_enabled=False, default_theme="midnight", default_accent="violet"
    )

    assert partial == {"theme": "midnight", "accent": "cyan"}
    assert turned_off == {"theme": "midnight", "accent": "violet"}


def test_resolve_appearance_ignores_unknown_names():
    resolved = resolve_appearance(
        {"theme": "bogus", "accent": "plaid"}, user_themes_enabled=True, default_theme=None, default_accent="nope"
    )

    assert resolved == {"theme": DEFAULT_THEME, "accent": DEFAULT_ACCENT}
