import pytest

from app.core import setting_keys
from app.models.collection import Collection, CollectionItem
from app.models.comic import Comic, Volume
from app.models.job import JobStatus, JobType, ScanJob
from app.models.series import Series
from app.models.tags import Character
from app.models.setting import SystemSetting
from app.models.user import User
from tests.factories import create_comic


def _insert_decade_timeline_fixture(browser_server):
    session = browser_server["db_factory"]()
    try:
        character = Character(name="Decade Smoke")
        session.add(character)
        session.flush()

        volume_id = browser_server["seed"]["volume_id"]
        volume = session.get(Volume, volume_id)
        root = volume.series.library.active_root
        comic_ids = []
        for offset, year in enumerate(range(2000, 2013), start=1):
            comic = create_comic(
                session, volume, root, f"decade-smoke-{year}.cbz",
                number=str(100 + offset),
                title=f"Decade Smoke {year}",
                year=year,
                filename=f"decade-smoke-{year}.cbz",
                page_count=3,
            )
            comic.characters.append(character)
            comic_ids.append(comic.id)

        session.commit()
        return character.id, comic_ids
    finally:
        session.close()


def _remove_decade_timeline_fixture(browser_server, character_id, comic_ids):
    session = browser_server["db_factory"]()
    try:
        character = session.get(Character, character_id)
        if character is not None:
            character.comics.clear()
            session.delete(character)
        if comic_ids:
            session.query(Comic).filter(Comic.id.in_(comic_ids)).delete(synchronize_session=False)
        session.commit()
    finally:
        session.close()


def _add_duplicate_collection_context(browser_server):
    session = browser_server["db_factory"]()
    try:
        comic = session.get(Comic, browser_server["seed"]["in_progress_comic_id"])
        original_series_group = comic.series_group
        comic.series_group = "Smoke Group"
        collection = Collection(name="Smoke Group", description="Generated from SeriesGroup")
        session.add(collection)
        session.flush()
        session.add(CollectionItem(collection_id=collection.id, comic_id=comic.id))
        session.commit()
        return collection.id, original_series_group
    finally:
        session.close()


def _remove_duplicate_collection_context(browser_server, collection_id, original_series_group):
    session = browser_server["db_factory"]()
    try:
        comic = session.get(Comic, browser_server["seed"]["in_progress_comic_id"])
        if comic is not None:
            comic.series_group = original_series_group
        collection = session.get(Collection, collection_id)
        if collection is not None:
            session.delete(collection)
        session.commit()
    finally:
        session.close()


def _add_large_cover_browser_fixture(browser_server):
    session = browser_server["db_factory"]()
    try:
        volume = session.get(Volume, browser_server["seed"]["volume_id"])
        root = volume.series.library.active_root
        comic_ids = []

        for offset in range(61):
            comic = create_comic(
                session,
                volume,
                root,
                f"cover-browser-large-{offset}.cbz",
                number=str(1000 + offset),
                title=f"Cover Browser Large {offset}",
                year=2025,
                filename=f"cover-browser-large-{offset}.cbz",
                page_count=3,
            )
            comic_ids.append(comic.id)

        session.commit()
        return comic_ids
    finally:
        session.close()


def _remove_large_cover_browser_fixture(browser_server, comic_ids):
    session = browser_server["db_factory"]()
    try:
        if comic_ids:
            session.query(Comic).filter(Comic.id.in_(comic_ids)).delete(synchronize_session=False)
            session.commit()
    finally:
        session.close()


def _add_library_letter_jump_fixture(browser_server):
    session = browser_server["db_factory"]()
    try:
        volume = session.get(Volume, browser_server["seed"]["volume_id"])
        library = volume.series.library
        series_rows = [
            *[Series(name=f"Alpha Jump {index:02d}", library=library) for index in range(60)],
            *[Series(name=f"X Jump Target {index:02d}", library=library) for index in range(3)],
            *[Series(name=f"Z Jump Tail {index:02d}", library=library) for index in range(55)],
        ]
        session.add_all(series_rows)
        session.flush()
        library_id = library.id
        series_ids = [series.id for series in series_rows]
        session.commit()
        return library_id, series_ids
    finally:
        session.close()


def _remove_library_letter_jump_fixture(browser_server, series_ids):
    session = browser_server["db_factory"]()
    try:
        if series_ids:
            session.query(Series).filter(Series.id.in_(series_ids)).delete(synchronize_session=False)
            session.commit()
    finally:
        session.close()


def _add_loaded_letter_jump_fixture(browser_server):
    session = browser_server["db_factory"]()
    try:
        volume = session.get(Volume, browser_server["seed"]["volume_id"])
        library = volume.series.library
        series_rows = [
            *[Series(name=f"Alpha Loaded {index:02d}", library=library) for index in range(49)],
            Series(name="S Jump Target", library=library),
            Series(name="Z Loaded Tail", library=library),
        ]
        session.add_all(series_rows)
        session.flush()
        library_id = library.id
        series_ids = [series.id for series in series_rows]
        session.commit()
        return library_id, series_ids
    finally:
        session.close()


@pytest.mark.browser
def test_continue_reading_page_shows_in_progress_items_and_opens_reader(page, browser_server):
    seed = browser_server["seed"]
    page.goto(f"{browser_server['base_url']}/continue-reading", wait_until="networkidle")

    page.get_by_role("heading", name="Continue Reading").wait_for()
    page.wait_for_selector(f"text={seed['in_progress_comic_title']}")

    assert page.locator(f"text={seed['completed_comic_title']}").count() == 0

    page.get_by_role("link", name="Continue").click()

    page.wait_for_url(f"**/reader/{seed['in_progress_comic_id']}*")
    page.locator(".reader-container").wait_for()
    page.locator(".nav-zone.center").click()
    assert page.locator(".reader-toolbar").filter(has_text=seed["in_progress_comic_title"]).first.is_visible()


@pytest.mark.browser
def test_reading_list_can_open_reader_and_return(page, browser_server):
    seed = browser_server["seed"]
    page.goto(
        f"{browser_server['base_url']}/reading-lists/{seed['reading_list_id']}",
        wait_until="networkidle",
    )

    page.get_by_role("heading", name=seed["reading_list_name"]).wait_for()
    page.get_by_text(seed["active_comic_summary"]).wait_for()
    page.get_by_role("button", name="Continue").click()

    page.wait_for_url(f"**/reader/{seed['in_progress_comic_id']}*")
    page.locator(".reader-container").wait_for()

    page.locator(".nav-zone.center").click()
    context_badge = page.locator(".reader-toolbar").filter(has_text=seed["reading_list_name"]).first
    context_badge.wait_for()

    page.get_by_role("button", name="Close").click()

    page.wait_for_url(f"**/reading-lists/{seed['reading_list_id']}")
    page.get_by_role("heading", name=seed["reading_list_name"]).wait_for()


@pytest.mark.browser
def test_cover_browser_switches_view_modes_and_returns_to_reading_list(page, browser_server):
    seed = browser_server["seed"]
    page.goto(
        f"{browser_server['base_url']}/reading-lists/{seed['reading_list_id']}",
        wait_until="networkidle",
    )

    page.get_by_role("heading", name=seed["reading_list_name"]).wait_for()
    page.locator("a[title='Cover Browser']").click()

    page.wait_for_url(f"**/browse/reading_list/{seed['reading_list_id']}?start_comic_id=0")
    page.locator(".browser-container").wait_for()
    page.locator(f"text=1 / 3").wait_for()

    page.get_by_role("button", name="Theater View (t)").click()
    theater_label = page.locator(".theater-view .absolute.bottom-8 span")
    theater_label.wait_for()
    assert f"Smoke Series #{seed['active_comic_number']}" in theater_label.inner_text()

    page.keyboard.press("ArrowRight")
    page.locator("text=2 / 3").wait_for()

    page.get_by_role("button", name="Close").click()

    page.wait_for_url(f"**/reading-lists/{seed['reading_list_id']}")
    page.get_by_role("heading", name=seed["reading_list_name"]).wait_for()


@pytest.mark.browser
def test_comic_detail_cover_opens_series_cover_browser_at_current_cover_and_returns(page, browser_server):
    seed = browser_server["seed"]
    page.goto(
        f"{browser_server['base_url']}/comics/{seed['active_comic_id']}",
        wait_until="networkidle",
    )

    page.get_by_role("heading", name=f"{seed['series_name']} #{seed['active_comic_number']}").wait_for()
    page.locator("[data-comic-cover-browser-link]").click()

    page.wait_for_url(f"**/browse/series/{seed['series_id']}*start_comic_id={seed['active_comic_id']}*")
    assert f"return_to=%2Fcomics%2F{seed['active_comic_id']}" in page.url
    page.wait_for_function(
        """
        (comicId) => {
            const state = document.querySelector('.browser-container')?._x_dataStack?.[0];
            return state?.mode === 'theater' && state?.currentImages?.[0]?.comic_id === comicId;
        }
        """,
        arg=seed["active_comic_id"],
    )
    theater_label = page.locator(".theater-view .absolute.bottom-8 span")
    theater_label.wait_for()
    assert f"{seed['series_name']} #{seed['active_comic_number']}" in theater_label.inner_text()

    page.get_by_role("button", name="Close").click()
    page.wait_for_url(f"**/comics/{seed['active_comic_id']}")
    page.get_by_role("heading", name=f"{seed['series_name']} #{seed['active_comic_number']}").wait_for()


@pytest.mark.browser
def test_comic_detail_download_option_follows_user_permission(page, browser_server):
    seed = browser_server["seed"]
    detail_url = f"{browser_server['base_url']}/comics/{seed['active_comic_id']}"
    heading_name = f"{seed['series_name']} #{seed['active_comic_number']}"

    page.goto(detail_url, wait_until="networkidle")
    page.get_by_role("heading", name=heading_name).wait_for()
    page.get_by_role("button", name="More Options").click()

    download_link = page.locator("[data-download-comic]")
    download_link.wait_for()
    assert download_link.get_attribute("href") == f"/api/comics/{seed['active_comic_id']}/download"

    session = browser_server["db_factory"]()
    try:
        user = session.get(User, seed["user_id"])
        user.can_download = False
        session.commit()
    finally:
        session.close()

    page.goto(detail_url, wait_until="networkidle")
    page.get_by_role("heading", name=heading_name).wait_for()
    page.get_by_role("button", name="More Options").click()
    page.get_by_text("Read in Incognito").wait_for()
    assert page.locator("[data-download-comic]").count() == 0


def _set_downloads_enabled(browser_server, enabled: bool) -> None:
    session = browser_server["db_factory"]()
    try:
        setting = session.query(SystemSetting).filter(SystemSetting.key == setting_keys.SERVER_DOWNLOADS_ENABLED).first()
        if setting is None:
            setting = SystemSetting(key=setting_keys.SERVER_DOWNLOADS_ENABLED, value="", category="server", data_type="bool")
            session.add(setting)
        setting.value = "true" if enabled else "false"
        session.commit()
    finally:
        session.close()


@pytest.mark.browser
def test_admin_user_form_notes_when_downloads_are_off_site_wide(page, browser_server):
    session = browser_server["db_factory"]()
    try:
        session.get(User, browser_server["seed"]["user_id"]).is_superuser = True
        session.commit()
    finally:
        session.close()
    _set_downloads_enabled(browser_server, False)

    try:
        page.goto(f"{browser_server['base_url']}/admin/users", wait_until="networkidle")
        page.get_by_role("row").filter(has_text="browser-user").first.get_by_role("button", name="Edit").click()

        note = page.locator("[data-downloads-disabled-note]:visible")
        note.wait_for()
        assert "turned off site-wide" in note.inner_text()
        assert note.get_by_role("link", name="Settings").get_attribute("href") == "/admin/settings#server.downloads_enabled"
    finally:
        _set_downloads_enabled(browser_server, True)


@pytest.mark.browser
def test_cover_browser_deep_link_anchors_without_walking_prior_manifest_pages(page, browser_server):
    seed = browser_server["seed"]
    comic_ids = _add_large_cover_browser_fixture(browser_server)
    target_comic_id = comic_ids[-1]
    request_urls = []
    page.on("request", lambda request: request_urls.append(request.url))

    try:
        page.goto(
            f"{browser_server['base_url']}/browse/volume/{seed['volume_id']}?start_comic_id={target_comic_id}",
            wait_until="networkidle",
        )

        page.wait_for_function(
            """
            (comicId) => {
                const state = document.querySelector('.browser-container')?._x_dataStack?.[0];
                return state?.mode === 'theater'
                    && state?.currentImages?.[0]?.comic_id === comicId
                    && state?.baseOffset > 0
                    && state?.items?.length < state?.total;
            }
            """,
            arg=target_comic_id,
        )

        manifest_urls = [url for url in request_urls if "/api/comics/covers/manifest" in url]
        assert len(manifest_urls) == 1
        assert f"anchor_comic_id={target_comic_id}" in manifest_urls[0]
        assert not any("offset=60" in url for url in manifest_urls)

        with page.expect_response(
            lambda response: "/api/comics/covers/manifest" in response.url
            and "offset=0" in response.url
            and "limit=4" in response.url
        ):
            page.keyboard.press("g")
            page.locator(".grid-view").evaluate(
                "(el) => { el.scrollTop = 0; el.dispatchEvent(new Event('scroll')); }"
            )

        page.wait_for_function(
            """
            () => {
                const state = document.querySelector('.browser-container')?._x_dataStack?.[0];
                const ids = state?.items?.map((item) => item.comic_id) || [];
                return state?.baseOffset === 0
                    && ids.length === state?.total
                    && new Set(ids).size === ids.length;
            }
            """
        )
    finally:
        _remove_large_cover_browser_fixture(browser_server, comic_ids)


@pytest.mark.browser
def test_library_letter_jump_replaces_infinite_window_and_continues_forward(page, browser_server):
    library_id, series_ids = _add_library_letter_jump_fixture(browser_server)

    try:
        page.goto(f"{browser_server['base_url']}/libraries/{library_id}", wait_until="networkidle")
        page.get_by_role("heading", name="Browser Test Library").wait_for()

        page.get_by_role("button", name="Jump to X").click()
        page.wait_for_function(
            """
            () => {
                const state = document.querySelector('[x-data="libraryView()"]')?._x_dataStack?.[0];
                const names = state?.items?.map((item) => item.name) || [];
                return state?.mode === 'infinite'
                    && state?.page === 2
                    && names.includes('X Jump Target 00')
                    && !names.includes('Alpha Jump 00');
            }
            """
        )

        target = page.get_by_text("X Jump Target 00")
        target.wait_for()
        assert target.is_visible()

        page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
        page.wait_for_function(
            """
            () => {
                const state = document.querySelector('[x-data="libraryView()"]')?._x_dataStack?.[0];
                const names = state?.items?.map((item) => item.name) || [];
                return state?.page === 3 && names.includes('Z Jump Tail 54');
            }
            """
        )
    finally:
        _remove_library_letter_jump_fixture(browser_server, series_ids)


@pytest.mark.browser
def test_library_letter_jump_scrolls_without_reload_when_page_is_loaded(page, browser_server):
    library_id, series_ids = _add_loaded_letter_jump_fixture(browser_server)
    request_urls = []

    try:
        page.goto(f"{browser_server['base_url']}/libraries/{library_id}", wait_until="networkidle")
        page.get_by_role("button", name="Jump to S").wait_for()
        page.on("request", lambda request: request_urls.append(request.url))

        page.get_by_role("button", name="Jump to S").click()

        page.get_by_text("S Jump Target").wait_for()
        page.wait_for_function(
            """
            () => {
                const state = document.querySelector('[x-data="libraryView()"]')?._x_dataStack?.[0];
                return state?.activeLetter === 'S'
                    && state?.loadedStartPage === 1
                    && window.scrollY > 0;
            }
            """
        )
        page.wait_for_timeout(300)

        series_requests = [
            url for url in request_urls
            if f"/api/libraries/{library_id}/series?" in url
        ]
        assert not any("page=1" in url for url in series_requests)
    finally:
        _remove_library_letter_jump_fixture(browser_server, series_ids)


@pytest.mark.browser
def test_cover_browser_lazy_loads_large_manifest_pages(page, browser_server):
    seed = browser_server["seed"]
    comic_ids = _add_large_cover_browser_fixture(browser_server)
    request_urls = []
    page.on("request", lambda request: request_urls.append(request.url))

    try:
        page.goto(
            f"{browser_server['base_url']}/browse/volume/{seed['volume_id']}",
            wait_until="networkidle",
        )

        page.locator(".browser-container").wait_for()
        page.locator("text=1 / 64").wait_for()
        manifest_urls = [url for url in request_urls if "/api/comics/covers/manifest" in url]
        assert any("offset=0" in url and "limit=60" in url for url in manifest_urls)
        assert not any("offset=60" in url for url in manifest_urls)

        with page.expect_response(lambda response: "/api/comics/covers/manifest" in response.url and "offset=60" in response.url):
            page.locator(".grid-view").evaluate(
                "(el) => { el.scrollTop = el.scrollHeight; el.dispatchEvent(new Event('scroll')); }"
            )

        page.wait_for_function("document.querySelectorAll('.grid-view > div.cursor-pointer').length === 64")
    finally:
        _remove_large_cover_browser_fixture(browser_server, comic_ids)


@pytest.mark.browser
def test_quick_search_navigates_to_reading_list(page, browser_server):
    seed = browser_server["seed"]
    page.goto(f"{browser_server['base_url']}/", wait_until="networkidle")

    page.locator("[data-omnibox-open='desktop']").click()
    page.locator("[data-omnibox] input").fill("Crossover")
    page.get_by_role("group", name="Reading Lists").get_by_role("option", name=seed["reading_list_name"]).click()

    page.wait_for_url(f"**/reading-lists/{seed['reading_list_id']}")
    page.get_by_role("heading", name=seed["reading_list_name"]).wait_for()


@pytest.mark.browser
def test_creator_role_chip_still_opens_role_search(page, browser_server):
    seed = browser_server["seed"]
    page.goto(
        f"{browser_server['base_url']}/comics/{seed['in_progress_comic_id']}",
        wait_until="networkidle",
    )

    page.get_by_role("heading", name=f"{seed['series_name']} #{seed['in_progress_comic_number']}").wait_for()
    page.get_by_role("link", name="Casey Smoke").click()

    page.wait_for_url("**/search?field=writer&value=Casey%20Smoke&operator=equal")
    page.get_by_role("heading", name="Advanced Search").wait_for()


@pytest.mark.browser
def test_library_timeline_deep_link_shows_character_history_and_search_handoff(page, browser_server):
    seed = browser_server["seed"]
    page.goto(
        f"{browser_server['base_url']}/timelines?type=character&name=Captain%20Smoke",
        wait_until="networkidle",
    )

    page.get_by_role("heading", name="Captain Smoke").wait_for()
    page.get_by_text("Generated from metadata embedded in your comic files.").wait_for()
    page.locator("h3").filter(has_text=f"{seed['series_name']} #{seed['in_progress_comic_number']}").wait_for()
    page.get_by_text(f"{seed['reading_list_name']} · Part 3").wait_for()
    assert page.get_by_text(f"{seed['reading_list_name']} #3").count() == 0

    page.get_by_role("link", name="View Matching Issues").click()

    page.wait_for_url("**/search*")
    page.get_by_role("heading", name="Advanced Search").wait_for()


@pytest.mark.browser
def test_character_tag_chip_opens_timeline_before_search_handoff(page, browser_server):
    seed = browser_server["seed"]
    page.goto(
        f"{browser_server['base_url']}/comics/{seed['in_progress_comic_id']}",
        wait_until="networkidle",
    )

    page.get_by_role("heading", name=f"{seed['series_name']} #{seed['in_progress_comic_number']}").wait_for()
    page.get_by_role("link", name="Captain Smoke").click()

    page.wait_for_url("**/timelines?type=character&name=Captain%20Smoke")
    page.get_by_role("heading", name="Captain Smoke").wait_for()
    page.locator("h3").filter(has_text=f"{seed['series_name']} #{seed['in_progress_comic_number']}").wait_for()

    page.get_by_role("link", name="View Matching Issues").click()

    page.wait_for_url("**/search*")
    page.get_by_role("heading", name="Advanced Search").wait_for()


@pytest.mark.browser
def test_timeline_subject_type_toggle_clears_search_input(page, browser_server):
    page.goto(f"{browser_server['base_url']}/timelines", wait_until="networkidle")

    search_input = page.get_by_placeholder("Search characters or teams")
    search_input.fill("Captain")

    page.get_by_role("button", name="Team").click()

    assert search_input.input_value() == ""
    page.get_by_role("heading", name="Character and Team History").wait_for()


@pytest.mark.browser
def test_timeline_entry_shows_series_group_metadata_as_one_collection_badge(page, browser_server):
    seed = browser_server["seed"]
    collection_id, original_series_group = _add_duplicate_collection_context(browser_server)

    try:
        page.goto(
            f"{browser_server['base_url']}/timelines?type=character&name=Captain%20Smoke",
            wait_until="networkidle",
        )

        page.get_by_role("heading", name="Captain Smoke").wait_for()
        row = page.locator("[data-timeline-entry-card]").filter(
            has_text=f"{seed['series_name']} #{seed['in_progress_comic_number']}"
        ).first
        row.wait_for()

        assert row.get_by_text("Smoke Group").count() == 1
    finally:
        _remove_duplicate_collection_context(browser_server, collection_id, original_series_group)


@pytest.mark.browser
def test_library_timeline_groups_long_histories_by_decade(page, browser_server):
    character_id, comic_ids = _insert_decade_timeline_fixture(browser_server)

    try:
        page.goto(
            f"{browser_server['base_url']}/timelines?type=character&name=Decade%20Smoke",
            wait_until="networkidle",
        )

        page.get_by_role("heading", name="Decade Smoke").wait_for()
        page.get_by_text("grouping it by decade").wait_for()
        page.get_by_text("2000s").wait_for()
        page.get_by_text("2010s").wait_for()

        issue_heading = page.locator("h3").filter(has_text="Smoke Series #101")
        assert issue_heading.count() == 0 or not issue_heading.first.is_visible()

        page.get_by_role("button").filter(has_text="2000s").click()

        issue_heading.first.wait_for()
    finally:
        _remove_decade_timeline_fixture(browser_server, character_id, comic_ids)


@pytest.mark.browser
def test_scanning_indicator_only_runs_for_admins(page, browser_server):
    base_url = browser_server["base_url"]
    session = browser_server["db_factory"]()
    try:
        user = session.get(User, browser_server["seed"]["user_id"])
        library_name = user.accessible_libraries[0].name
        session.add(ScanJob(
            library_id=user.accessible_libraries[0].id,
            job_type=JobType.SCAN,
            status=JobStatus.RUNNING,
        ))
        session.commit()

        active_job_requests = []
        page.on("request", lambda request: active_job_requests.append(request.url)
                if request.url.endswith("/api/jobs/active") else None)
        indicator = page.get_by_text(f"Scanning {library_name}...")

        # Signed out, then as a reader: the route is admin-only, so the page doesn't ask
        page.goto(f"{base_url}/404", wait_until="networkidle")
        page.evaluate("window.parker.storage.setString('token', 'browser-token')")
        page.goto(f"{base_url}/404", wait_until="networkidle")
        assert active_job_requests == []
        assert indicator.count() == 0

        user.is_superuser = True
        session.commit()
        page.goto(f"{base_url}/404", wait_until="networkidle")

        indicator.wait_for()
        assert len(active_job_requests) == 1
    finally:
        session.query(ScanJob).delete()
        session.commit()
        session.close()
