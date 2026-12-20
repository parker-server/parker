import pytest


def _color(page, selector: str, prop: str) -> str:
    return page.eval_on_selector(selector, f"el => getComputedStyle(el).{prop}")


@pytest.mark.browser
def test_tailwind_gray_and_blue_follow_theme_variables(page, browser_server):
    page.goto(f"{browser_server['base_url']}/insights", wait_until="networkidle")
    eyebrow = "p.text-blue-300"
    card = "a[href$='/timelines']"
    creator_link = "a[href$='/insights/creator-chemistry'] .text-blue-fixed-300"
    timeline_link = "a[href$='/timelines'] .text-gray-300"

    # Defaults match Tailwind's own palette, opacity classes included.
    assert _color(page, "body", "backgroundColor") == "rgb(17, 24, 39)"
    assert _color(page, eyebrow, "color") == "rgb(147, 197, 253)"
    assert _color(page, card, "backgroundColor") == "rgba(31, 41, 55, 0.8)"

    page.evaluate(
        """() => {
            const root = document.documentElement.style;
            root.setProperty('--gray-900', '1 2 3');
            root.setProperty('--gray-800', '4 5 6');
            root.setProperty('--accent-300', '7 8 9');
        }"""
    )

    assert _color(page, "body", "backgroundColor") == "rgb(1, 2, 3)"
    # The card animates color changes, so wait for it to settle.
    page.wait_for_function(
        "([selector, expected]) => getComputedStyle(document.querySelector(selector)).backgroundColor === expected",
        arg=[card, "rgba(4, 5, 6, 0.8)"],
        timeout=2000,
    )
    assert _color(page, eyebrow, "color") == "rgb(7, 8, 9)"
    # Creator chemistry keeps its own blue whatever the accent, and the
    # timeline card stays neutral so no accent matches a chemistry color.
    assert _color(page, creator_link, "color") == "rgb(147, 197, 253)"
    assert _color(page, timeline_link, "color") == "rgb(209, 213, 219)"


@pytest.mark.browser
def test_white_and_other_hues_are_tailwinds_own_until_a_theme_sets_them(page, browser_server):
    page.goto(f"{browser_server['base_url']}/insights", wait_until="networkidle")
    page.evaluate(
        """() => {
            for (const name of ['text-white', 'text-white-fixed', 'text-red-400', 'bg-red-900/30']) {
                const probe = document.createElement('span');
                probe.id = `probe-${name.replace('/', '-')}`;
                probe.className = name;
                document.body.append(probe);
            }
        }"""
    )
    page.wait_for_function("getComputedStyle(document.getElementById('probe-text-red-400')).color === 'rgb(248, 113, 113)'")
    assert _color(page, "#probe-text-white", "color") == "rgb(255, 255, 255)"
    assert _color(page, "#probe-bg-red-900-30", "backgroundColor") == "rgba(127, 29, 29, 0.3)"

    page.evaluate(
        """() => {
            const root = document.documentElement.style;
            root.setProperty('--white', '1 2 3');
            root.setProperty('--red-400', '4 5 6');
            root.setProperty('--red-900', '7 8 9');
        }"""
    )

    assert _color(page, "#probe-text-white", "color") == "rgb(1, 2, 3)"
    assert _color(page, "#probe-text-red-400", "color") == "rgb(4, 5, 6)"
    assert _color(page, "#probe-bg-red-900-30", "backgroundColor") == "rgba(7, 8, 9, 0.3)"
    # Text on solid colors, covers and dark overlays never follows the theme.
    assert _color(page, "#probe-text-white-fixed", "color") == "rgb(255, 255, 255)"


@pytest.mark.browser
def test_timeline_color_pairs_keep_their_blue_whatever_the_accent(page, browser_server):
    page.goto(f"{browser_server['base_url']}/timelines", wait_until="networkidle")
    page.evaluate("document.documentElement.dataset.accent = 'emerald'")

    # Page chrome follows the accent...
    assert _color(page, "p.text-blue-300", "color") == "rgb(110, 231, 183)"
    # ...but Character stays blue so it never matches Team's green.
    assert _color(page, "button:has-text('Character')", "backgroundColor") == "rgb(37, 99, 235)"


@pytest.mark.browser
def test_home_rail_icons_keep_their_own_color_whatever_the_accent(page, browser_server):
    page.goto(f"{browser_server['base_url']}/", wait_until="networkidle")
    heading = page.get_by_role("heading", name="Jump Back In")
    heading.wait_for()
    page.evaluate("document.documentElement.dataset.accent = 'emerald'")

    # Each rail icon has its own color, so the accent never makes two of them match.
    assert heading.locator("svg").evaluate("el => getComputedStyle(el).color") == "rgb(147, 197, 253)"


@pytest.mark.browser
def test_checkboxes_follow_the_accent(page, browser_server):
    page.goto(f"{browser_server['base_url']}/user/settings", wait_until="networkidle")
    checkbox = "input[type='checkbox']"

    assert _color(page, checkbox, "accentColor") == "rgb(37, 99, 235)"
    page.evaluate("document.documentElement.dataset.accent = 'cyan'")
    assert _color(page, checkbox, "accentColor") == "rgb(14, 116, 144)"


@pytest.mark.browser
def test_admin_stat_and_card_colors_keep_their_blue_whatever_the_accent(page, browser_server):
    from app.models.user import User

    session = browser_server["db_factory"]()
    session.get(User, browser_server["seed"]["user_id"]).is_superuser = True
    session.commit()
    session.close()
    base_url = browser_server["base_url"]

    # Total Series sits beside green and purple stats, so it keeps its own blue.
    page.goto(f"{base_url}/admin/stats", wait_until="networkidle")
    page.evaluate("document.documentElement.dataset.accent = 'cyan'")
    assert _color(page, "div.text-3xl.text-blue-fixed-400", "color") == "rgb(96, 165, 250)"

    # Each dashboard card has its own color, so Libraries keeps its blue whatever the accent.
    page.goto(f"{base_url}/admin/", wait_until="networkidle")
    page.evaluate("document.documentElement.dataset.accent = 'cyan'")
    libraries_icon = "a[href$='/admin/libraries'] svg"
    assert _color(page, libraries_icon, "color") == "rgb(147, 197, 253)"


@pytest.mark.browser
def test_reader_page_color_sets_keep_their_blue_whatever_the_accent(page, browser_server):
    base_url, seed = browser_server["base_url"], browser_server["seed"]

    # Issues read sits beside green time and purple pages, so it keeps its own blue.
    page.goto(f"{base_url}/user/dashboard", wait_until="networkidle")
    page.evaluate("document.documentElement.dataset.accent = 'cyan'")
    assert _color(page, "div.text-base.text-blue-fixed-400", "color") == "rgb(96, 165, 250)"

    # Character chips are blue beside green teams and purple locations.
    page.goto(f"{base_url}/comics/{seed['in_progress_comic_id']}", wait_until="networkidle")
    page.evaluate("document.documentElement.dataset.accent = 'cyan'")
    chip = page.get_by_role("link", name="Captain Smoke")
    assert chip.evaluate("el => getComputedStyle(el).color") == "rgb(191, 219, 254)"


def _html_theme(page) -> list[str]:
    return page.evaluate("[document.documentElement.dataset.theme, document.documentElement.dataset.accent]")


def _pick(page, selector: str) -> None:
    with page.expect_response(lambda response: "/api/users/me/preferences" in response.url and response.request.method == "PATCH") as saved:
        page.click(selector)
    assert saved.value.ok


@pytest.mark.browser
def test_picked_theme_applies_right_away_and_on_every_page_but_the_reader(page, browser_server, monkeypatch):
    from app.core import setting_keys
    from app.models.user import User

    base_url, seed = browser_server["base_url"], browser_server["seed"]
    # Template defaults come from the cached settings, which bypass the test database.
    defaults = {
        setting_keys.FEATURES_USER_THEMES_ENABLED: True,
        setting_keys.UI_DEFAULT_THEME: "default",
        setting_keys.UI_DEFAULT_ACCENT: "blue",
    }
    monkeypatch.setattr("app.core.templates.get_cached_setting", lambda key, default=None: defaults.get(key, default))

    try:
        page.goto(f"{base_url}/user/settings", wait_until="networkidle")
        assert _html_theme(page) == ["default", "blue"]

        _pick(page, '[data-theme-option="noir"]')
        _pick(page, '[data-accent-option="cyan"]')
        assert _html_theme(page) == ["noir", "cyan"]
        assert page.get_attribute('[data-theme-option="noir"]', "aria-checked") == "true"

        # The server renders the saved theme from now on.
        page.goto(f"{base_url}/series/{seed['series_id']}", wait_until="networkidle")
        assert _html_theme(page) == ["noir", "cyan"]
        assert page.eval_on_selector("body", "el => getComputedStyle(el).backgroundColor") == "rgb(10, 10, 11)"

        page.goto(f"{base_url}/reader/{seed['active_comic_id']}", wait_until="networkidle")
        assert _html_theme(page) == ["default", "blue"]

        page.goto(f"{base_url}/user/settings", wait_until="networkidle")
        _pick(page, "#appearance >> text=Reset to default")
        assert _html_theme(page) == ["default", "blue"]
        page.reload(wait_until="networkidle")
        assert _html_theme(page) == ["default", "blue"]
    finally:
        session = browser_server["db_factory"]()
        session.get(User, seed["user_id"]).appearance = None
        session.commit()
        session.close()
