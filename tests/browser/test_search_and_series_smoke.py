import json
from datetime import timedelta
from urllib.parse import parse_qs, quote, urlparse

import pytest
from sqlalchemy import func, select

from app.models.comic import Comic, Volume
from app.models.interactions import UserVolumeFollow
from app.models.series import Series
from app.models.smart_list import SmartList
from app.models.tags import Character
from app.core.templates import templates
from tests.factories import create_comic


FITTING_SUMMARY = (
    "On a station in the depths of space, a host of alien facehuggers have just been hatched, "
    "destined to implant into humans and birth even deadlier Xenomorphs. But not all facehuggers "
    "have such ill intent! Meet Facehuggie, the friendliest Facehugger!"
)

LONG_SUMMARY = (
    "A sprawling space-horror synopsis follows a salvage crew through a station full of sealed "
    "doors, bad choices, and worse biological surprises. The story tracks every desperate turn as "
    "the survivors realize the outbreak has already moved through the vents, the command deck, and "
    "the only shuttle bay still attached to the station. Every log entry adds another impossible "
    "choice, another sealed corridor, and another reason the crew cannot trust the map, the captain, "
    "or the emergency broadcast promising rescue from just beyond the quarantine line."
)

WIDE_FITTING_SUMMARY = " ".join(["ill"] * 95)


def _set_series_summary(browser_server, summary):
    seed = browser_server["seed"]
    session = browser_server["db_factory"]()
    try:
        series = session.get(Series, seed["series_id"])
        series.summary_override = summary
        session.commit()
    finally:
        session.close()


def _set_volume_summary(browser_server, summary):
    seed = browser_server["seed"]
    session = browser_server["db_factory"]()
    try:
        volume = session.get(Volume, seed["volume_id"])
        volume.summary_override = summary
        session.commit()
    finally:
        session.close()


def _insert_following_arrival(browser_server):
    seed = browser_server["seed"]
    session = browser_server["db_factory"]()
    try:
        follow = session.scalar(
            select(UserVolumeFollow).where(
                UserVolumeFollow.user_id == seed["user_id"],
                UserVolumeFollow.volume_id == seed["volume_id"],
            )
        )
        assert follow is not None

        volume = session.get(Volume, seed["volume_id"])
        root = volume.series.library.active_root
        new_issue = create_comic(
            session, volume, root, "smoke-future-shock.cbz",
            number="4",
            title="Smoke Future Shock",
            year=2026,
            page_count=3,
            created_at=follow.followed_at + timedelta(minutes=1),
            updated_at=follow.followed_at + timedelta(minutes=1),
            filename="smoke-future-shock.cbz",
        )
        session.commit()
        session.refresh(new_issue)
        return new_issue.id, new_issue.title
    finally:
        session.close()


def _add_extra_detail_characters(browser_server):
    seed = browser_server["seed"]
    session = browser_server["db_factory"]()
    names = [f"ZZ Lazy Detail Character {index:02d}" for index in range(26)]
    try:
        comic = session.get(Comic, seed["in_progress_comic_id"])
        characters = [Character(name=name) for name in names]
        comic.characters.extend(characters)
        session.add_all(characters)
        session.commit()
        return names
    finally:
        session.close()


def _add_second_volume_issue(browser_server):
    seed = browser_server["seed"]
    session = browser_server["db_factory"]()
    try:
        series = session.get(Series, seed["series_id"])
        root = series.library.active_root
        volume = Volume(series=series, volume_number=2)
        session.add(volume)
        session.flush()
        comic = create_comic(
            session,
            volume,
            root,
            "smoke-volume-two-1.cbz",
            number="1",
            title="Smoke Volume Two Begins",
            filename="smoke-volume-two-1.cbz",
            page_count=3,
        )
        session.commit()
        return volume.id, comic.id
    finally:
        session.close()


def _remove_volume(browser_server, volume_id):
    session = browser_server["db_factory"]()
    try:
        volume = session.get(Volume, volume_id)
        if volume is not None:
            for comic in list(volume.comics):
                session.delete(comic)
            session.delete(volume)
            session.commit()
    finally:
        session.close()


def _remove_comic(browser_server, comic_id):
    session = browser_server["db_factory"]()
    try:
        comic = session.get(Comic, comic_id)
        if comic is not None:
            session.delete(comic)
            session.commit()
    finally:
        session.close()


def _remove_extra_detail_characters(browser_server, names):
    session = browser_server["db_factory"]()
    try:
        characters = session.scalars(select(Character).where(Character.name.in_(names))).all()
        for character in characters:
            character.comics.clear()
            session.delete(character)
        session.commit()
    finally:
        session.close()


@pytest.mark.browser
def test_search_page_finds_matching_comic_by_title(page, browser_server):
    seed = browser_server["seed"]
    page.goto(f"{browser_server['base_url']}/search", wait_until="networkidle")

    page.get_by_role("heading", name="Advanced Search").wait_for()

    first_rule = page.locator(".space-y-4 > div").first
    first_rule.locator("select").nth(0).select_option("title")
    rule_input = first_rule.locator("input[x-model='rule.value'][type='text']")
    rule_input.fill(seed["active_comic_title"])

    page.get_by_role("button", name="Search Comics").click()

    results_section = page.locator("div[x-show='hasSearched']")
    results_section.wait_for()
    page.wait_for_selector("text=Results")
    results_title = results_section.locator("p.text-sm.text-gray-400").filter(has_text=seed["active_comic_title"]).first
    results_title.wait_for()
    assert results_title.is_visible()


@pytest.mark.browser
def test_search_page_suggests_genres_as_you_type(page, browser_server):
    page.goto(f"{browser_server['base_url']}/search", wait_until="networkidle")

    page.get_by_role("heading", name="Advanced Search").wait_for()
    first_rule = page.locator(".space-y-4 > div").first
    first_rule.locator("select").nth(0).select_option("genre")

    tag_input = first_rule.locator("input[placeholder='Type to find...']")
    tag_input.fill("Galaxy")

    page.get_by_text(browser_server["seed"]["genre_name"], exact=True).wait_for()


@pytest.mark.browser
def test_search_operator_options_match_selected_field(page, browser_server):
    page.goto(f"{browser_server['base_url']}/search", wait_until="networkidle")

    page.get_by_role("heading", name="Advanced Search").wait_for()

    first_rule = page.locator(".space-y-4 > div").first
    field_select = first_rule.locator("select").nth(0)
    operator_select = first_rule.locator("select").nth(1)

    def operator_values():
        return operator_select.locator("option").evaluate_all(
            "(options) => options.map((option) => option.value)"
        )

    field_select.select_option("year")
    assert operator_values() == ["equal", "not_equal", "at_least", "at_most", "is_empty", "is_not_empty"]
    assert operator_select.input_value() == "equal"
    year_input = first_rule.locator("input[x-model='rule.value'][type='number']")
    assert year_input.get_attribute("step") == "1"
    assert year_input.get_attribute("max") in (None, "")

    field_select.select_option("series")
    assert operator_values() == ["equal", "not_equal", "contains", "does_not_contain"]

    field_select.select_option("library")
    assert operator_values() == ["equal", "not_equal", "contains", "does_not_contain"]

    field_select.select_option("language")
    assert operator_values() == ["equal", "not_equal", "contains", "does_not_contain", "is_empty", "is_not_empty"]

    field_select.select_option("writer")
    assert operator_values() == [
        "equal",
        "not_equal",
        "contains",
        "does_not_contain",
        "must_contain",
        "is_empty",
        "is_not_empty",
    ]


@pytest.mark.browser
def test_search_sort_field_selects_natural_default_order(page, browser_server):
    page.goto(f"{browser_server['base_url']}/search", wait_until="networkidle")

    page.get_by_role("heading", name="Advanced Search").wait_for()

    first_rule = page.locator(".space-y-4 > div").first
    first_rule.locator("select").nth(0).select_option("title")
    first_rule.locator("input[x-model='rule.value'][type='text']").fill("Smoke")

    sort_select = page.locator("select[x-model='sortBy']")
    order_select = page.locator("select[x-model='sortOrder']")

    sort_select.select_option("page_count")
    assert order_select.input_value() == "desc"

    sort_select.select_option("title")
    assert order_select.input_value() == "asc"

    sort_select.select_option("series")
    assert order_select.input_value() == "asc"

    with page.expect_response(
        lambda response: "/api/comics/search" in response.url and response.request.method == "POST"
    ) as response_info:
        page.get_by_role("button", name="Search Comics").click()

    response = response_info.value
    payload = json.loads(response.request.post_data or "{}")

    assert response.status == 200
    assert payload["sort_by"] == "series"
    assert payload["sort_order"] == "asc"

    order_select.select_option("desc")

    with page.expect_response(
        lambda response: "/api/comics/search" in response.url and response.request.method == "POST"
    ) as response_info:
        page.get_by_role("button", name="Search Comics").click()

    response = response_info.value
    payload = json.loads(response.request.post_data or "{}")

    assert response.status == 200
    assert payload["sort_by"] == "series"
    assert payload["sort_order"] == "desc"


@pytest.mark.browser
def test_series_detail_page_filters_read_items(page, browser_server):
    seed = browser_server["seed"]
    page.goto(f"{browser_server['base_url']}/series/{seed['series_id']}", wait_until="networkidle")

    page.wait_for_selector(f"text={seed['series_name']}")
    page.wait_for_selector(f"text={seed['completed_comic_title']}")
    page.wait_for_selector(f"text={seed['active_comic_title']}")

    page.get_by_role("button", name="Read Only", exact=True).click()

    page.wait_for_timeout(300)
    assert page.locator(f"text={seed['completed_comic_title']}").first.is_visible()
    assert page.locator(f"text={seed['active_comic_title']}").count() == 0


@pytest.mark.browser
def test_series_issues_mark_new_volume_boundaries(page, browser_server, monkeypatch):
    original_get_system_setting = templates.env.globals["get_system_setting"]
    divider_setting = {"enabled": True}

    def get_system_setting(key, default=None):
        if key == "ui.series_issue_volume_dividers":
            return divider_setting["enabled"]
        return original_get_system_setting(key, default)

    monkeypatch.setitem(templates.env.globals, "get_system_setting", get_system_setting)
    volume_id, comic_id = _add_second_volume_issue(browser_server)
    seed = browser_server["seed"]

    try:
        page.goto(f"{browser_server['base_url']}/series/{seed['series_id']}", wait_until="networkidle")
        page.get_by_role("button", name="Issues").click()

        divider = page.locator("[data-volume-divider='true']")
        divider.wait_for()
        assert divider.count() == 1
        assert divider.locator(f'a[href*="/comics/{comic_id}"]').is_visible()
        assert divider.locator("[data-volume-divider-line]").evaluate(
            "element => getComputedStyle(element).width"
        ) == "2px"
        divider_height = divider.locator("a > div").first.bounding_box()["height"]
        regular_height = page.locator("[data-volume-divider='false']").first.locator(
            "a > div"
        ).first.bounding_box()["height"]
        assert divider_height == pytest.approx(regular_height, abs=0.1)

        divider_setting["enabled"] = False
        page.reload(wait_until="networkidle")
        page.get_by_role("button", name="Issues").click()
        page.wait_for_selector(f'a[href*="/comics/{comic_id}"]')
        assert page.locator("[data-volume-divider='true']").count() == 0
    finally:
        _remove_volume(browser_server, volume_id)


@pytest.mark.browser
def test_series_and_volume_details_tabs_lazy_load_metadata(page, browser_server):
    seed = browser_server["seed"]
    request_urls = []
    page.on("request", lambda request: request_urls.append(request.url))

    series_details_path = f"/api/series/{seed['series_id']}/details"
    page.goto(f"{browser_server['base_url']}/series/{seed['series_id']}", wait_until="networkidle")
    page.wait_for_selector(f"text={seed['series_name']}")
    assert not any(series_details_path in url for url in request_urls)

    page.get_by_role("button", name="Details").click()
    page.wait_for_selector("text=Captain Smoke")
    page.wait_for_selector("text=Casey Smoke")
    assert any(series_details_path in url for url in request_urls)

    request_urls.clear()
    volume_details_path = f"/api/volumes/{seed['volume_id']}/details"
    page.goto(f"{browser_server['base_url']}/volumes/{seed['volume_id']}", wait_until="networkidle")
    page.get_by_role("heading", name="Volume 1").wait_for()
    assert not any(volume_details_path in url for url in request_urls)

    page.get_by_role("button", name="Details").click()
    page.wait_for_selector("text=Captain Smoke")
    page.wait_for_selector("text=Casey Smoke")
    assert any(volume_details_path in url for url in request_urls)


@pytest.mark.browser
def test_series_details_show_less_removes_expanded_metadata_chips(page, browser_server):
    seed = browser_server["seed"]
    names = _add_extra_detail_characters(browser_server)
    target_name = names[-1]

    try:
        page.goto(f"{browser_server['base_url']}/series/{seed['series_id']}", wait_until="networkidle")
        page.get_by_role("button", name="Details").click()

        page.get_by_role("button", name="Show 2 more").click()
        page.get_by_text(target_name).wait_for()

        page.get_by_role("button", name="Show Less").click()
        page.get_by_text(target_name).wait_for(state="detached")
        page.get_by_role("button", name="Show 2 more").wait_for()
    finally:
        _remove_extra_detail_characters(browser_server, names)


@pytest.mark.browser
def test_series_detail_read_more_appears_for_long_summary(page, browser_server):
    seed = browser_server["seed"]
    _set_series_summary(browser_server, LONG_SUMMARY)

    page.goto(f"{browser_server['base_url']}/series/{seed['series_id']}", wait_until="networkidle")

    page.get_by_role("button", name="Read More").wait_for()


@pytest.mark.browser
def test_series_detail_read_more_stays_hidden_when_long_summary_fits(page, browser_server):
    assert len(WIDE_FITTING_SUMMARY) > 280
    seed = browser_server["seed"]
    _set_series_summary(browser_server, WIDE_FITTING_SUMMARY)

    page.set_viewport_size({"width": 1600, "height": 900})
    page.goto(f"{browser_server['base_url']}/series/{seed['series_id']}", wait_until="networkidle")

    synopsis = page.locator("[data-series-synopsis]")
    synopsis.wait_for()
    page.wait_for_function(
        """
        () => {
            const el = document.querySelector('[data-series-synopsis]');
            return el && el.textContent.length > 280;
        }
        """
    )
    assert not page.get_by_role("button", name="Read More").is_visible()


@pytest.mark.browser
def test_series_detail_read_more_stays_hidden_for_short_summary(page, browser_server):
    seed = browser_server["seed"]
    _set_series_summary(browser_server, FITTING_SUMMARY)

    page.goto(f"{browser_server['base_url']}/series/{seed['series_id']}", wait_until="networkidle")

    page.get_by_text(FITTING_SUMMARY).wait_for()
    assert not page.get_by_role("button", name="Read More").is_visible()


@pytest.mark.browser
def test_volume_detail_read_more_appears_for_long_summary(page, browser_server):
    seed = browser_server["seed"]
    _set_volume_summary(browser_server, LONG_SUMMARY)

    page.goto(f"{browser_server['base_url']}/volumes/{seed['volume_id']}", wait_until="networkidle")

    page.get_by_role("button", name="Read More").wait_for()


@pytest.mark.browser
def test_volume_detail_read_more_stays_hidden_for_short_summary(page, browser_server):
    seed = browser_server["seed"]
    _set_volume_summary(browser_server, FITTING_SUMMARY)

    page.goto(f"{browser_server['base_url']}/volumes/{seed['volume_id']}", wait_until="networkidle")

    page.get_by_text(FITTING_SUMMARY).wait_for()
    assert not page.get_by_role("button", name="Read More").is_visible()


@pytest.mark.browser
def test_volume_detail_follow_toggle_persists_after_reload(page, browser_server):
    seed = browser_server["seed"]
    page.goto(f"{browser_server['base_url']}/volumes/{seed['volume_id']}", wait_until="networkidle")

    page.get_by_role("heading", name="Volume 1").wait_for()
    follow_button = page.get_by_role("button", name="Follow")
    follow_button.click()

    page.get_by_role("button", name="Following").wait_for()

    page.reload(wait_until="networkidle")
    page.get_by_role("button", name="Following").wait_for()


@pytest.mark.browser
def test_dashboard_following_page_can_unfollow_volume(page, browser_server):
    seed = browser_server["seed"]
    page.goto(f"{browser_server['base_url']}/volumes/{seed['volume_id']}", wait_until="networkidle")

    page.get_by_role("button", name="Follow").click()
    page.get_by_role("button", name="Following").wait_for()

    page.goto(f"{browser_server['base_url']}/user/dashboard", wait_until="networkidle")
    page.get_by_role("link", name="Manage Following").click()

    page.wait_for_url("**/user/following")
    page.get_by_role("heading", name="Following").wait_for()
    page.wait_for_selector(f"text={seed['series_name']}")

    page.get_by_role("button", name="Unfollow").click()

    page.wait_for_selector("text=Nothing followed yet")
    assert page.locator(f"text={seed['series_name']}").count() == 0


@pytest.mark.browser
def test_pinned_library_home_rail_opens_series_detail(page, browser_server):
    seed = browser_server["seed"]

    page.goto(f"{browser_server['base_url']}/libraries", wait_until="networkidle")
    page.get_by_role("heading", name="Your Libraries").wait_for()
    page.get_by_role("button", name="Pin Browser Test Library to Home").click()
    page.get_by_role("button", name="Unpin Browser Test Library from Home").wait_for()

    page.goto(f"{browser_server['base_url']}/", wait_until="networkidle")
    page.get_by_role("heading", name="Pinned Libraries").wait_for()
    pinned_block = page.locator("div").filter(has=page.get_by_role("heading", name="Pinned Libraries")).first
    pinned_block.get_by_role("heading", name="Browser Test Library").wait_for()
    pinned_block.locator(f'a[href*="/series/{seed["series_id"]}"]').first.click()

    page.wait_for_url(f"**/series/{seed['series_id']}")
    page.get_by_role("heading", name=seed["series_name"]).wait_for()


@pytest.mark.browser
def test_home_following_arrival_appears_after_import_and_clears_after_reading(page, browser_server):
    seed = browser_server["seed"]

    page.goto(f"{browser_server['base_url']}/volumes/{seed['volume_id']}", wait_until="networkidle")
    page.get_by_role("button", name="Follow").click()
    page.get_by_role("button", name="Following").wait_for()

    page.goto(f"{browser_server['base_url']}/", wait_until="networkidle")
    assert page.get_by_role("heading", name="New from Following").count() == 0

    new_issue_id, new_issue_title = _insert_following_arrival(browser_server)

    try:
        page.reload(wait_until="networkidle")
        rail = page.locator("div").filter(has=page.get_by_role("heading", name="New from Following")).first
        page.get_by_role("heading", name="New from Following").wait_for()
        rail.locator(f"text={new_issue_title}").first.wait_for()

        rail.locator(f'a[href*="/reader/{new_issue_id}"]').first.click()
        page.wait_for_url(f"**/reader/{new_issue_id}*")
        page.locator(".reader-container").wait_for()
        page.keyboard.press("ArrowRight")
        page.wait_for_timeout(300)

        page.goto(f"{browser_server['base_url']}/", wait_until="networkidle")
        assert page.get_by_role("heading", name="New from Following").count() == 0

        resume_rail = page.locator("div").filter(has=page.get_by_role("heading", name="Jump Back In")).first
        page.get_by_role("heading", name="Jump Back In").wait_for()
        resume_rail.locator(f"text={new_issue_title}").first.wait_for()
    finally:
        _remove_comic(browser_server, new_issue_id)


def _series_issue_count(browser_server):
    session = browser_server["db_factory"]()
    try:
        return session.scalar(
            select(func.count(Comic.id)).join(Volume).where(Volume.series_id == browser_server["seed"]["series_id"])
        )
    finally:
        session.close()


def _open_smoke_series_search(page, browser_server):
    filters = json.dumps([{"field": "series", "operator": "contains", "value": ["smoke"]}])
    page.goto(f"{browser_server['base_url']}/search?filters={quote(filters)}", wait_until="networkidle")
    page.get_by_role("heading", name="Advanced Search").wait_for()


def _series_result_card(page, browser_server):
    return page.locator("[data-series-results] a").filter(has_text=browser_server["seed"]["series_name"])


@pytest.mark.browser
def test_search_page_series_mode_groups_matching_issues_into_series(page, browser_server):
    seed = browser_server["seed"]
    issue_count = _series_issue_count(browser_server)
    _open_smoke_series_search(page, browser_server)

    results = page.locator("div[x-show='hasSearched']")
    results.get_by_text(f"{issue_count} found", exact=True).wait_for()
    assert page.locator("[data-result-mode='issues']").get_attribute("aria-pressed") == "true"
    assert page.locator("[data-series-results]").count() == 0

    page.locator("[data-result-mode='series']").click()

    card = _series_result_card(page, browser_server)
    card.wait_for()
    assert card.count() == 1
    assert card.get_by_text(f"{issue_count} matching issues").is_visible()
    results.get_by_text("1 series found", exact=True).wait_for()
    assert card.get_attribute("href").endswith(f"/series/{seed['series_id']}")
    # Issue-only sorts are unavailable for series
    assert page.locator("select[x-model='sortBy'] option[value='title']").is_disabled()
    assert page.locator("select[x-model='sortBy'] option[value='page_count']").is_disabled()

    page.locator("[data-result-mode='issues']").click()
    results.get_by_text(f"{issue_count} found", exact=True).wait_for()
    results.locator("p.text-sm.text-gray-400").filter(has_text=seed["active_comic_title"]).first.wait_for()
    assert page.locator("[data-series-results]").count() == 0


@pytest.mark.browser
def test_quick_search_see_all_series_opens_series_mode_search(page, browser_server):
    page.goto(f"{browser_server['base_url']}/", wait_until="networkidle")

    # Words out of order still match, as in quick search
    page.locator("[data-omnibox-open='desktop']").click()
    page.locator("[data-omnibox] input").fill("series smoke")
    page.get_by_role("option", name="See all matching series").click()

    page.wait_for_url("**/search?*result_mode=series*")
    _series_result_card(page, browser_server).wait_for()
    assert page.locator("[data-result-mode='series']").get_attribute("aria-pressed") == "true"
    assert page.locator(".space-y-4 > div").count() == 2


@pytest.mark.browser
def test_saved_search_reopens_in_series_mode(page, browser_server):
    _open_smoke_series_search(page, browser_server)
    page.locator("[data-result-mode='series']").click()
    _series_result_card(page, browser_server).wait_for()

    page.get_by_role("button", name="Save").click()
    page.get_by_role("heading", name="Save Configuration").wait_for()
    page.locator("input[placeholder=\"e.g. 'Alan Moore 80s'\"]").fill("Browser Series Mode Search")
    page.get_by_role("button", name="Save to Search Menu").click()

    page.locator("[data-result-mode='issues']").click()
    page.locator("div[x-show='hasSearched']").get_by_text(f"{_series_issue_count(browser_server)} found", exact=True).wait_for()

    page.get_by_role("button", name="Load").click()
    saved_row = page.locator("div.cursor-pointer").filter(has_text="Browser Series Mode Search").first
    saved_row.wait_for()
    saved_row.click()

    _series_result_card(page, browser_server).wait_for()
    assert page.locator("[data-result-mode='series']").get_attribute("aria-pressed") == "true"


@pytest.mark.browser
def test_quick_search_advanced_link_matches_words_in_any_order(page, browser_server):
    seed = browser_server["seed"]
    page.goto(f"{browser_server['base_url']}/", wait_until="networkidle")

    page.locator("[data-omnibox-open='desktop']").click()
    page.locator("[data-omnibox] input").fill("series: smoke")
    page.get_by_role("link", name='Advanced Search for "series: smoke"').click()

    page.wait_for_url("**/search?*filters=*")
    results = page.locator("div[x-show='hasSearched']")
    results.get_by_text(f"{_series_issue_count(browser_server)} found", exact=True).wait_for()
    results.locator("p.text-sm.text-gray-400").filter(has_text=seed["active_comic_title"]).first.wait_for()
    assert page.locator("[data-result-mode='issues']").get_attribute("aria-pressed") == "true"
    rules = page.locator(".space-y-4 > div")
    assert rules.count() == 2
    assert [rules.nth(i).locator("span.bg-blue-600 > span").inner_text() for i in range(2)] == ["series", "smoke"]


def _open_omnibox(page, query=""):
    page.locator("[data-omnibox-open='desktop']").click()
    omnibox = page.locator("[data-omnibox]")
    omnibox.wait_for(state="visible")
    if query:
        omnibox.locator("input").fill(query)
    return omnibox


@pytest.mark.browser
def test_omnibox_filter_shows_one_kind_of_result(page, browser_server):
    seed = browser_server["seed"]
    page.goto(f"{browser_server['base_url']}/", wait_until="networkidle")
    omnibox = _open_omnibox(page, "smoke")
    omnibox.get_by_role("group", name="People").wait_for()

    omnibox.get_by_role("button", name="Issues").click()
    omnibox.get_by_role("group", name="People").wait_for(state="hidden")
    issue = omnibox.get_by_role("option", name=seed["active_comic_title"])
    assert f"{seed['series_name']} #{seed['active_comic_number']}" in issue.inner_text()
    assert omnibox.get_by_role("button", name="Issues").get_attribute("aria-pressed") == "true"

    issue.click()
    page.wait_for_url(f"**/comics/{seed['active_comic_id']}")


@pytest.mark.browser
def test_omnibox_says_when_nothing_matches_and_offers_advanced_search(page, browser_server):
    page.goto(f"{browser_server['base_url']}/", wait_until="networkidle")
    omnibox = _open_omnibox(page, "zzqx")

    omnibox.get_by_text('Nothing found for "zzqx"').wait_for()
    omnibox.get_by_role("link", name='Advanced Search for "zzqx"').click()
    page.wait_for_url("**/search?*filters=*zzqx*")


@pytest.mark.browser
def test_omnibox_ignores_slow_results_for_an_older_search(page, browser_server):
    seed = browser_server["seed"]
    page.goto(f"{browser_server['base_url']}/", wait_until="networkidle")
    held = []
    page.route("**/api/search/quick?q=Casey*", lambda route: held.append(route))

    omnibox = _open_omnibox(page)
    with page.expect_request("**/api/search/quick?q=Casey*"):
        omnibox.locator("input").fill("Casey")
    omnibox.locator("input").fill("Crossover")
    result = omnibox.get_by_role("option", name=seed["reading_list_name"])
    result.wait_for()

    with page.expect_response("**/api/search/quick?q=Casey*") as response:
        held[0].continue_()
    response.value.finished()
    page.wait_for_timeout(100)
    assert result.is_visible()
    assert omnibox.get_by_role("option", name="Casey Smoke").count() == 0


@pytest.mark.browser
def test_omnibox_remembers_recent_results_for_each_user(page, browser_server):
    seed = browser_server["seed"]
    page.goto(f"{browser_server['base_url']}/", wait_until="networkidle")
    omnibox = _open_omnibox(page, "Crossover")
    omnibox.get_by_role("option", name=seed["reading_list_name"]).click()
    page.wait_for_url(f"**/reading-lists/{seed['reading_list_id']}")

    omnibox = _open_omnibox(page)
    recent_item = omnibox.get_by_role("group", name="Recently opened").get_by_role("option")
    recent_item.wait_for()
    assert seed["reading_list_name"] in recent_item.inner_text()
    assert "Reading List" in recent_item.inner_text()
    assert recent_item.get_attribute("href").endswith(f"/reading-lists/{seed['reading_list_id']}")

    omnibox.get_by_role("group", name="Recent searches").get_by_role("option", name="Crossover").click()
    assert omnibox.locator("input").input_value() == "Crossover"
    omnibox.get_by_role("group", name="Reading Lists").wait_for()
    omnibox.get_by_role("button", name="Clear search").click()

    # Someone else signed in on the same browser doesn't see them
    page.evaluate(
        """
        () => window.parker.storage.setString(
            'token', `x.${btoa(JSON.stringify({ sub: 'someone-else', exp: 9999999999 }))}.x`
        )
        """
    )
    page.keyboard.press("Escape")
    omnibox = _open_omnibox(page)
    omnibox.get_by_text("Find series, issues, creators").wait_for()
    assert omnibox.get_by_role("option").count() == 0

    page.evaluate("() => window.parker.storage.remove('token')")
    page.keyboard.press("Escape")
    omnibox = _open_omnibox(page)
    omnibox.get_by_role("button", name="Clear recent").click()
    omnibox.get_by_text("Find series, issues, creators").wait_for()
    page.reload(wait_until="networkidle")
    omnibox = _open_omnibox(page)
    omnibox.get_by_text("Find series, issues, creators").wait_for()


def _url_params(page):
    return {key: values[0] for key, values in parse_qs(urlparse(page.url).query).items()}


@pytest.mark.browser
def test_search_page_address_follows_search_and_back_restores_it(page, browser_server):
    seed = browser_server["seed"]
    title = seed["active_comic_title"]
    page.goto(f"{browser_server['base_url']}/search", wait_until="networkidle")
    page.get_by_role("heading", name="Advanced Search").wait_for()

    first_rule = page.locator(".space-y-4 > div").first
    first_rule.locator("select").nth(0).select_option("title")
    first_rule.locator("input[x-model='rule.value'][type='text']").fill(title)
    page.get_by_role("button", name="Search Comics").click()
    page.locator("div[x-show='hasSearched'] p.text-sm.text-gray-400").filter(has_text=title).first.wait_for()

    params = _url_params(page)
    assert json.loads(params["filters"]) == [{"field": "title", "operator": "contains", "value": title}]
    assert "result_mode" not in params

    page.locator("[data-result-mode='series']").click()
    card = _series_result_card(page, browser_server)
    card.wait_for()
    assert _url_params(page)["result_mode"] == "series"

    card.click()
    page.wait_for_url(f"**/series/{seed['series_id']}")
    page.go_back()

    def assert_search_restored():
        _series_result_card(page, browser_server).wait_for()
        assert page.locator("[data-result-mode='series']").get_attribute("aria-pressed") == "true"
        assert page.locator("input[x-model='rule.value'][type='text']").first.input_value() == title

    assert_search_restored()
    # A fresh load of the address restores it too, not just the browser's page cache
    page.reload(wait_until="networkidle")
    assert_search_restored()


@pytest.mark.browser
def test_smart_list_edits_survive_reload_and_still_update_that_list(page, browser_server):
    seed = browser_server["seed"]
    session = browser_server["db_factory"]()
    try:
        smart_list = SmartList(
            user_id=seed["user_id"],
            name="Browser Smart Edit",
            query_config={
                "match": "all",
                "filters": [{"field": "series", "operator": "contains", "value": ["smoke"]}],
                "sort_by": "created",
                "sort_order": "desc",
                "limit": 50,
                "offset": 0,
            },
        )
        session.add(smart_list)
        session.commit()
        smart_list_id = smart_list.id
    finally:
        session.close()

    try:
        page.goto(f"{browser_server['base_url']}/search?smart_list_id={smart_list_id}", wait_until="networkidle")
        page.locator("div[x-show='hasSearched']").get_by_text(f"{_series_issue_count(browser_server)} found", exact=True).wait_for()
        assert _url_params(page)["smart_list_id"] == str(smart_list_id)

        # Edit the loaded smart list, then reload as Back would
        page.locator("[data-result-mode='series']").click()
        _series_result_card(page, browser_server).wait_for()
        page.reload(wait_until="networkidle")
        _series_result_card(page, browser_server).wait_for()
        assert _url_params(page)["smart_list_id"] == str(smart_list_id)

        page.get_by_role("button", name="Save").click()
        update_button = page.get_by_role("button", name="Update Smart List")
        update_button.wait_for()
        update_button.click()
        page.get_by_text("Smart List updated!").wait_for()

        session = browser_server["db_factory"]()
        try:
            lists = session.scalars(select(SmartList).where(SmartList.name == "Browser Smart Edit")).all()
            assert len(lists) == 1
            assert lists[0].query_config["result_mode"] == "series"
        finally:
            session.close()
    finally:
        session = browser_server["db_factory"]()
        try:
            for row in session.scalars(select(SmartList).where(SmartList.name == "Browser Smart Edit")).all():
                session.delete(row)
            session.commit()
        finally:
            session.close()


@pytest.mark.browser
def test_search_too_long_for_the_address_is_kept_behind_a_state_key(page, browser_server):
    page.goto(f"{browser_server['base_url']}/search", wait_until="networkidle")
    long_url = page.evaluate(
        """
        () => {
            const filters = [{ field: 'series', operator: 'contains', value: ['smoke'] }];
            for (let i = 0; i < 40; i += 1) {
                filters.push({ field: 'series', operator: 'does_not_contain', value: [`Long excluded series name number ${i} padding`] });
            }
            return window.parker.searchHandoff.buildUrl({ match: 'all', filters });
        }
        """
    )
    page.goto(f"{browser_server['base_url']}{long_url}", wait_until="networkidle")
    page.locator("div[x-show='hasSearched']").get_by_text(f"{_series_issue_count(browser_server)} found", exact=True).wait_for()

    page.locator("[data-result-mode='series']").click()
    _series_result_card(page, browser_server).wait_for()
    params = _url_params(page)
    assert "state_key" in params and "filters" not in params

    page.reload(wait_until="networkidle")
    _series_result_card(page, browser_server).wait_for()
    assert page.locator("[data-result-mode='series']").get_attribute("aria-pressed") == "true"
    assert page.locator(".space-y-4 > div").count() == 41


def _selection_card(page, comic_id):
    return page.locator(f'[data-selection-card][data-comic-id="{comic_id}"]')


def _selection_count(page):
    return page.evaluate("Alpine.store('batch').count")


@pytest.mark.browser
def test_volume_detail_shift_click_selects_a_range_of_issues(page, browser_server):
    seed = browser_server["seed"]
    volume_url = f"{browser_server['base_url']}/volumes/{seed['volume_id']}"
    page.goto(volume_url, wait_until="networkidle")

    first = _selection_card(page, seed["completed_comic_id"])
    second = _selection_card(page, seed["active_comic_id"])
    third = _selection_card(page, seed["in_progress_comic_id"])
    first.wait_for()

    first.get_by_test_id("comic-select-toggle").click()
    assert _selection_count(page) == 1
    page.get_by_role("button", name="Mark Unread").wait_for()

    third.locator("a").first.click(modifiers=["Shift"])
    assert _selection_count(page) == 3
    assert page.url == volume_url
    assert len(page.context.pages) == 1
    page.get_by_role("button", name="Mark Read").wait_for()

    # Shift-clicking a selected issue deselects the range back to the last one clicked.
    second.locator("a").first.click(modifiers=["Shift"])
    assert _selection_count(page) == 1
    assert page.evaluate(f"Alpine.store('batch').has({seed['completed_comic_id']})")


@pytest.mark.browser
def test_volume_detail_cover_click_selects_while_selecting(page, browser_server):
    seed = browser_server["seed"]
    volume_url = f"{browser_server['base_url']}/volumes/{seed['volume_id']}"
    page.goto(volume_url, wait_until="networkidle")

    first = _selection_card(page, seed["completed_comic_id"])
    second = _selection_card(page, seed["active_comic_id"])
    first.wait_for()

    first.get_by_test_id("comic-select-toggle").click()
    second.locator("a").first.click()
    assert _selection_count(page) == 2
    assert page.url == volume_url

    second.locator("a").first.click()
    assert _selection_count(page) == 1
    assert page.url == volume_url

    page.evaluate("Alpine.store('batch').clear()")
    second.locator("a").first.click()
    page.wait_for_url(f"**/reader/{seed['active_comic_id']}**")
