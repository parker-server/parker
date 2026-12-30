import threading
import time

import pytest
from sqlalchemy import func, select

from app.models.activity_log import ActivityLog
from app.models.bookmark import Bookmark
from app.models.reading_progress import ReadingProgress
from app.services.reading_progress import ReadingProgressService

TALL_SCROLL_PAGE_BYTES = b"""
<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="3200" viewBox="0 0 1200 3200">
  <rect width="1200" height="3200" fill="#111827"/>
  <rect x="72" y="72" width="1056" height="3056" rx="48" fill="#2563eb"/>
  <rect x="132" y="132" width="936" height="720" rx="32" fill="#0f172a"/>
  <text x="600" y="560" fill="#e5e7eb" font-size="120" text-anchor="middle" font-family="Arial, sans-serif">
    Long View Test
  </text>
</svg>
"""


@pytest.mark.browser
def test_reader_page_loads_and_exposes_reader_controls(page, browser_server):
    seed = browser_server["seed"]
    library_requests = []

    page.on(
        "request",
        lambda request: library_requests.append(request.url)
        if "/api/libraries" in request.url
        else None,
    )

    page.goto(f"{browser_server['base_url']}/reader/{seed['active_comic_id']}", wait_until="networkidle")

    page.wait_for_selector(".reader-container")
    page.wait_for_selector("img.reader-page")
    assert library_requests == []

    title_text = page.locator(".reader-toolbar .font-bold.text-white").first
    assert title_text.text_content() == f"{seed['series_name']} #{seed['active_comic_number']}"
    subtitle_text = page.locator(".reader-toolbar .text-xs.text-gray-400.truncate").first
    assert subtitle_text.text_content() == seed["active_comic_title"]

    page.locator(".nav-zone.center").click()
    page.wait_for_timeout(150)

    settings_button = page.locator("button[title='Settings']")
    settings_button.click()
    page.wait_for_selector(".settings-panel")
    assert page.locator(".settings-panel").is_visible()
    assert page.locator("text=Double Page (d)").is_visible()
    assert page.locator("text=Reduce Data Usage").is_visible()


@pytest.mark.browser
def test_reader_keyboard_shortcuts_panel_lists_current_bindings(page, browser_server):
    seed = browser_server["seed"]
    page.goto(f"{browser_server['base_url']}/reader/{seed['active_comic_id']}", wait_until="networkidle")

    page.wait_for_selector(".reader-container")
    page.locator(".nav-zone.center").click()

    shortcuts_button = page.locator("[data-keyboard-shortcuts-toggle]")
    assert shortcuts_button.is_visible()
    shortcuts_button.click()

    shortcuts_modal = page.locator("[data-keyboard-shortcuts-modal]")
    shortcuts_modal.wait_for(state="visible")
    for selector in [
        "[data-shortcut-next-page]",
        "[data-shortcut-previous-page]",
        "[data-shortcut-next-issue]",
        "[data-shortcut-previous-issue]",
        "[data-shortcut-goto]",
        "[data-shortcut-bookmarks]",
        "[data-shortcut-ui-lock]",
        "[data-shortcut-manga]",
        "[data-shortcut-double-page]",
        "[data-shortcut-fullscreen]",
        "[data-shortcut-magnifier]",
        "[data-shortcut-help]",
        "[data-shortcut-escape]",
    ]:
        assert page.locator(selector).is_visible()

    page.locator("[data-close-shortcuts]").click()
    shortcuts_modal.wait_for(state="hidden")

    page.keyboard.press("Shift+/")
    shortcuts_modal.wait_for(state="visible")
    page.keyboard.press("Escape")
    shortcuts_modal.wait_for(state="hidden")


@pytest.mark.browser
def test_reader_keyboard_navigation_persists_progress(page, browser_server):
    seed = browser_server["seed"]
    page.goto(f"{browser_server['base_url']}/reader/{seed['active_comic_id']}", wait_until="networkidle")

    page.wait_for_selector(".reader-container")
    page.keyboard.press("ArrowRight")
    page.wait_for_timeout(300)

    current_page_text = page.locator(".reader-controls .text-white.font-bold").first.text_content()
    assert current_page_text == "2"

    session = browser_server["db_factory"]()
    try:
        progress = session.scalar(
            select(ReadingProgress).where(
                ReadingProgress.user_id == seed["user_id"],
                ReadingProgress.comic_id == seed["active_comic_id"],
            )
        )
    finally:
        session.close()

    assert progress is not None
    assert progress.current_page == 1
    assert progress.completed is False


@pytest.mark.browser
def test_reader_paged_navigation_arrows_change_pages(page, browser_server):
    seed = browser_server["seed"]
    page.goto(f"{browser_server['base_url']}/reader/{seed['active_comic_id']}", wait_until="networkidle")

    page.wait_for_selector(".reader-container")
    page.locator(".nav-zone.center").click()

    next_page_button = page.locator(".reader-controls button").nth(2)
    next_page_button.click()
    page.wait_for_timeout(300)

    current_page_text = page.locator(".reader-controls .text-white.font-bold").first.text_content()
    assert current_page_text == "2"

    prev_page_button = page.locator(".reader-controls button").nth(1)
    prev_page_button.click()
    page.wait_for_timeout(300)

    current_page_text = page.locator(".reader-controls .text-white.font-bold").first.text_content()
    assert current_page_text == "1"


@pytest.mark.browser
def test_reader_magnifier_tool_inspects_pages_without_turning_them(page, browser_server):
    seed = browser_server["seed"]
    page.goto(f"{browser_server['base_url']}/reader/{seed['active_comic_id']}", wait_until="networkidle")

    page.wait_for_selector(".reader-container")
    page.locator(".nav-zone.center").click()
    page.locator("[data-magnifier-toggle]").click()

    page.wait_for_function(
        """
        () => document.querySelector('.reader-container')?._x_dataStack?.[0]?.magnifierEnabled === true
        """
    )

    reader_page = page.locator("img.reader-page").first
    page_box = reader_page.bounding_box()
    assert page_box is not None

    pointer_x = page_box["x"] + (page_box["width"] / 2)
    pointer_y = page_box["y"] + (page_box["height"] / 2)
    page.mouse.move(pointer_x, pointer_y)
    page.wait_for_selector("[data-reader-magnifier]", state="visible")

    magnifier_debug = page.evaluate(
        """
        (pointer) => {
            const reader = document.querySelector('.reader-container');
            const state = reader?._x_dataStack?.[0];
            const lens = document.querySelector('[data-reader-magnifier]');
            const pageImage = document.querySelector('img.reader-page');
            const zone = document.querySelector('.nav-zone.right');
            const lensRect = lens?.getBoundingClientRect();
            const lensStyle = lens ? getComputedStyle(lens) : null;
            return {
                enabled: state?.magnifierEnabled,
                visible: state?.magnifierVisible,
                pageIndex: state?.magnifierPageIndex,
                width: lensRect?.width,
                height: lensRect?.height,
                centerDeltaX: lensRect ? Math.abs((lensRect.left + (lensRect.width / 2)) - pointer.x) : null,
                centerDeltaY: lensRect ? Math.abs((lensRect.top + (lensRect.height / 2)) - pointer.y) : null,
                backgroundImage: lensStyle?.backgroundImage,
                pageCursor: pageImage ? getComputedStyle(pageImage).cursor : null,
                navPointerEvents: zone ? getComputedStyle(zone).pointerEvents : null,
            };
        }
        """,
        {"x": pointer_x, "y": pointer_y},
    )

    assert magnifier_debug["enabled"] is True
    assert magnifier_debug["visible"] is True
    assert magnifier_debug["pageIndex"] == 0
    assert magnifier_debug["width"] > magnifier_debug["height"]
    assert magnifier_debug["centerDeltaX"] < 1
    assert magnifier_debug["centerDeltaY"] < 1
    assert "/api/reader/" in magnifier_debug["backgroundImage"]
    assert magnifier_debug["pageCursor"] == "none"
    assert magnifier_debug["navPointerEvents"] == "none"

    page.locator("[data-magnifier-toggle]").click()
    page.wait_for_function(
        """
        () => document.querySelector('.reader-container')?._x_dataStack?.[0]?.magnifierEnabled === false
        """
    )


@pytest.mark.browser
def test_reader_paged_fit_modes_change_image_constraints(page, browser_server, monkeypatch):
    monkeypatch.setattr(
        "app.api.reader.ImageService.get_page_image",
        lambda self, file_path, page_index, sharpen=False, grayscale=False, transcode_webp=False: (
            TALL_SCROLL_PAGE_BYTES,
            False,
            "image/svg+xml",
        ),
    )

    seed = browser_server["seed"]
    page.goto(f"{browser_server['base_url']}/reader/{seed['active_comic_id']}", wait_until="networkidle")

    page.wait_for_selector(".reader-container")
    page.wait_for_selector("img.reader-page")
    page.locator(".nav-zone.center").click()

    def fit_debug():
        return page.evaluate(
            """
            () => {
                const image = document.querySelector('img.reader-page');
                const reader = document.querySelector('.reader-container');
                const state = reader?._x_dataStack?.[0];
                const rect = image?.getBoundingClientRect();
                return {
                    fitMode: state?.fitMode,
                    width: image?.style.width,
                    height: image?.style.height,
                    maxWidth: image?.style.maxWidth,
                    maxHeight: image?.style.maxHeight,
                    rectWidth: rect?.width,
                    rectHeight: rect?.height,
                };
            }
            """
        )

    select = page.locator(".reader-controls select")
    select.select_option("contain")
    page.wait_for_function(
        """
        () => document.querySelector('.reader-container')?._x_dataStack?.[0]?.fitMode === 'contain'
        """
    )
    contain = fit_debug()

    select.select_option("width")
    page.wait_for_function(
        """
        () => document.querySelector('.reader-container')?._x_dataStack?.[0]?.fitMode === 'width'
        """
    )
    width = fit_debug()

    select.select_option("height")
    page.wait_for_function(
        """
        () => document.querySelector('.reader-container')?._x_dataStack?.[0]?.fitMode === 'height'
        """
    )
    height = fit_debug()

    assert contain["width"] == "auto"
    assert contain["height"] == "100vh"
    assert contain["maxWidth"] == "100vw"
    assert contain["maxHeight"] == "100vh"
    assert width["width"] == "100vw"
    assert width["height"] == "auto"
    assert width["maxHeight"] == "none"
    assert width["rectWidth"] > contain["rectWidth"] * 2
    assert width["rectHeight"] > contain["rectHeight"] * 2
    assert height["width"] == "auto"
    assert height["height"] == "100vh"
    assert height["maxWidth"] == "none"


@pytest.mark.browser
def test_reader_fit_width_scrolls_tall_pages_and_preserves_edge_navigation(page, browser_server, monkeypatch):
    monkeypatch.setattr(
        "app.api.reader.ImageService.get_page_image",
        lambda self, file_path, page_index, sharpen=False, grayscale=False, transcode_webp=False: (
            TALL_SCROLL_PAGE_BYTES,
            False,
            "image/svg+xml",
        ),
    )

    seed = browser_server["seed"]
    page.goto(f"{browser_server['base_url']}/reader/{seed['active_comic_id']}", wait_until="networkidle")

    page.wait_for_selector(".reader-container")
    page.wait_for_selector("img.reader-page")
    page.locator(".nav-zone.center").click()
    page.locator(".reader-controls select").select_option("width")

    page.wait_for_function(
        """
        () => {
            const reader = document.querySelector('.reader-container');
            const content = document.querySelector('.reader-content');
            const state = reader?._x_dataStack?.[0];
            return state?.fitMode === 'width'
                && content?.classList.contains('reader-content-fit-width')
                && content.scrollHeight > content.clientHeight * 2;
        }
        """
    )

    page.evaluate(
        """
        () => {
            const content = document.querySelector('.reader-content');
            content.scrollTop = 900;
        }
        """
    )
    page.wait_for_timeout(150)

    debug_after_scroll = page.evaluate(
        """
        () => {
            const content = document.querySelector('.reader-content');
            const stage = document.querySelector('.reader-page-stage');
            const state = document.querySelector('.reader-container')?._x_dataStack?.[0];
            return {
                currentPage: state?.currentPage,
                pointerZone: state?.fitWidthPointerZone,
                scrollTop: content?.scrollTop ?? null,
                overflowY: content ? getComputedStyle(content).overflowY : null,
                stageHeight: stage?.getBoundingClientRect().height ?? null,
                contentHeight: content?.getBoundingClientRect().height ?? null,
            };
        }
        """
    )
    assert debug_after_scroll["currentPage"] == 0, debug_after_scroll
    assert debug_after_scroll["scrollTop"] > 500, debug_after_scroll
    assert debug_after_scroll["overflowY"] == "auto", debug_after_scroll
    assert debug_after_scroll["stageHeight"] > debug_after_scroll["contentHeight"], debug_after_scroll

    content_box = page.locator(".reader-content").bounding_box()
    assert content_box is not None
    page.mouse.move(content_box["x"] + content_box["width"] - 12, content_box["y"] + 120)
    page.wait_for_function(
        """
        () => document.querySelector('.reader-container')?._x_dataStack?.[0]?.fitWidthPointerZone === 'edge'
        """
    )
    page.mouse.click(content_box["x"] + content_box["width"] - 12, content_box["y"] + 120)
    page.wait_for_function(
        """
        () => document.querySelector('.reader-container')?._x_dataStack?.[0]?.currentPage === 1
        """
    )


@pytest.mark.browser
def test_reader_sends_one_progress_save_at_a_time(page, browser_server, monkeypatch):
    seed = browser_server["seed"]
    comic_id = seed["active_comic_id"]
    original_update_progress = ReadingProgressService.update_progress
    lock = threading.Lock()
    calls = {"active": 0, "max_active": 0, "finished": 0}

    def slow_update_progress(self, *args, **kwargs):
        with lock:
            calls["active"] += 1
            calls["max_active"] = max(calls["max_active"], calls["active"])
        try:
            # Hold each save open long enough for the next page turn to overlap it.
            time.sleep(0.3)
            return original_update_progress(self, *args, **kwargs)
        finally:
            with lock:
                calls["active"] -= 1
                calls["finished"] += 1

    monkeypatch.setattr(ReadingProgressService, "update_progress", slow_update_progress)

    session = browser_server["db_factory"]()
    try:
        session.query(ActivityLog).filter(ActivityLog.comic_id == comic_id).delete()
        session.commit()
    finally:
        session.close()

    reader_state = "document.querySelector('.reader-container')?._x_dataStack?.[0]"
    page.goto(f"{browser_server['base_url']}/reader/{comic_id}", wait_until="networkidle")
    page.wait_for_function(f"{reader_state}.meta.page_count === 3")
    page.keyboard.press("ArrowRight")
    page.keyboard.press("ArrowRight")

    page.wait_for_function(f"{reader_state}.currentPage === 2")
    page.wait_for_function(
        f"!{reader_state}.isProgressSaveInFlight && {reader_state}.pendingProgressPage === null",
        timeout=15000,
    )

    session = browser_server["db_factory"]()
    try:
        progress = session.scalar(
            select(ReadingProgress).where(
                ReadingProgress.user_id == seed["user_id"],
                ReadingProgress.comic_id == comic_id,
            )
        )
        assert progress is not None
        saved_page, completed = progress.current_page, progress.completed
        pages_logged = session.scalar(
            select(func.sum(ActivityLog.pages_read)).where(ActivityLog.comic_id == comic_id)
        )
        session.query(ActivityLog).filter(ActivityLog.comic_id == comic_id).delete()
        session.commit()
    finally:
        session.close()

    assert calls["finished"] == 2
    assert calls["max_active"] == 1
    assert saved_page == 2
    assert completed is True
    assert pages_logged == 2


@pytest.mark.browser
def test_reader_paged_scrubber_moves_to_selected_page_and_updates_progress(page, browser_server):
    seed = browser_server["seed"]
    page.goto(f"{browser_server['base_url']}/reader/{seed['active_comic_id']}", wait_until="networkidle")

    page.wait_for_selector(".reader-container")
    page.locator(".nav-zone.center").click()

    scrubber = page.locator("input.scrubber")
    scrubber_box = scrubber.bounding_box()
    assert scrubber_box is not None
    scrubber.click(position={"x": scrubber_box["width"] * 0.92, "y": scrubber_box["height"] / 2})
    page.wait_for_timeout(500)

    current_page_text = page.locator(".reader-controls .text-white.font-bold").first.text_content()
    assert current_page_text == "3"

    session = browser_server["db_factory"]()
    try:
        progress = session.scalar(
            select(ReadingProgress).where(
                ReadingProgress.user_id == seed["user_id"],
                ReadingProgress.comic_id == seed["active_comic_id"],
            )
        )
    finally:
        session.close()

    assert progress is not None
    assert progress.current_page == 2
    assert progress.completed is True


@pytest.mark.browser
def test_reader_bookmarks_save_jump_and_delete(page, browser_server):
    seed = browser_server["seed"]
    page.goto(f"{browser_server['base_url']}/reader/{seed['active_comic_id']}", wait_until="networkidle")

    page.wait_for_selector(".reader-container")
    page.locator(".nav-zone.center").click()
    page.locator("[data-bookmarks-toggle]").click()
    page.wait_for_selector("[data-bookmarks-modal]")

    label_input = page.locator("[data-bookmark-label-input]")
    label_input.fill("Intro beat")
    page.locator("[data-save-bookmark]").click()
    page.wait_for_selector("[data-bookmark-item]")

    bookmark_item = page.locator("[data-bookmark-item]").first
    assert bookmark_item.locator("text=Page 1").is_visible()
    assert bookmark_item.locator("text=Intro beat").is_visible()

    page.locator("[data-bookmark-edit]").click()
    edit_input = page.locator("[data-bookmark-edit-input]")
    edit_input.fill("Renamed beat")
    page.locator("[data-bookmark-save-edit]").click()
    page.wait_for_timeout(300)
    assert bookmark_item.locator("text=Renamed beat").is_visible()

    page.locator("[data-close-bookmarks]").click()
    page.locator(".reader-controls button").nth(2).click()
    page.wait_for_timeout(300)
    assert page.locator(".reader-controls .text-white.font-bold").first.text_content() == "2"
    page.locator(".reader-controls button").nth(2).click()
    page.wait_for_timeout(300)
    assert page.locator(".reader-controls .text-white.font-bold").first.text_content() == "3"

    page.locator("[data-bookmarks-toggle]").click()
    page.wait_for_selector("[data-bookmarks-modal]")
    page.locator("[data-bookmark-item]").first.locator("[data-jump-bookmark]").click()
    page.wait_for_timeout(300)
    assert page.locator(".reader-controls .text-white.font-bold").first.text_content() == "1"
    assert page.locator("[data-bookmark-detour]").is_visible()

    session = browser_server["db_factory"]()
    try:
        bookmark = session.scalar(
            select(Bookmark).where(
                Bookmark.user_id == seed["user_id"],
                Bookmark.comic_id == seed["active_comic_id"],
            )
        )
    finally:
        session.close()

    assert bookmark is not None
    assert bookmark.page_index == 0
    assert bookmark.label == "Renamed beat"

    page.locator(".reader-controls button").nth(2).click()
    page.wait_for_timeout(300)
    assert page.locator(".reader-controls .text-white.font-bold").first.text_content() == "2"

    session = browser_server["db_factory"]()
    try:
        progress = session.scalar(
            select(ReadingProgress).where(
                ReadingProgress.user_id == seed["user_id"],
                ReadingProgress.comic_id == seed["active_comic_id"],
            )
        )
    finally:
        session.close()

    assert progress is not None
    assert progress.current_page == 2
    assert progress.completed is True

    page.locator("[data-bookmark-detour-return]").click()
    page.wait_for_timeout(300)
    assert page.locator(".reader-controls .text-white.font-bold").first.text_content() == "3"
    assert page.locator("[data-bookmark-detour]").is_hidden()

    page.locator("[data-bookmarks-toggle]").click()
    page.wait_for_selector("[data-bookmarks-modal]")
    page.locator("[data-delete-bookmark]").click()
    page.wait_for_timeout(300)
    assert page.locator("[data-bookmark-item]").count() == 0


@pytest.mark.browser
def test_reader_double_page_mode_advances_as_spreads(page, browser_server):
    seed = browser_server["seed"]
    page.goto(f"{browser_server['base_url']}/reader/{seed['active_comic_id']}", wait_until="networkidle")

    page.wait_for_selector(".reader-container")
    page.locator(".nav-zone.center").click()
    page.locator("button[title='Settings']").click()
    page.locator("label:text('Double Page (d)')").locator("..").get_by_role("button").click()
    page.wait_for_timeout(250)

    page.wait_for_function(
        """
        () => {
            const reader = document.querySelector('.reader-container');
            const state = reader?._x_dataStack?.[0];
            return state?.viewMode === 'double' && document.querySelectorAll('img.reader-page').length === 1;
        }
        """
    )

    next_page_button = page.locator(".reader-controls button").nth(2)
    next_page_button.click()
    page.wait_for_timeout(300)

    current_page_text = page.locator(".reader-controls .text-white.font-bold").first.text_content()
    assert current_page_text == "2"
    assert page.locator("img.reader-page").count() == 2

    prev_page_button = page.locator(".reader-controls button").nth(1)
    prev_page_button.click()
    page.wait_for_timeout(300)

    current_page_text = page.locator(".reader-controls .text-white.font-bold").first.text_content()
    assert current_page_text == "1"
    assert page.locator("img.reader-page").count() == 1


@pytest.mark.browser
def test_reader_double_page_mode_persists_per_comic_without_leaking_to_other_books(page, browser_server):
    seed = browser_server["seed"]
    active_reader_url = f"{browser_server['base_url']}/reader/{seed['active_comic_id']}"
    in_progress_reader_url = f"{browser_server['base_url']}/reader/{seed['in_progress_comic_id']}"

    page.goto(active_reader_url, wait_until="networkidle")

    page.wait_for_selector(".reader-container")
    page.locator(".nav-zone.center").click()
    page.locator("button[title='Settings']").click()
    page.locator("label:text('Double Page (d)')").locator("..").get_by_role("button").click()
    page.wait_for_timeout(250)

    page.wait_for_function(
        """
        () => {
            const reader = document.querySelector('.reader-container');
            const state = reader?._x_dataStack?.[0];
            return state?.viewMode === 'double'
                && !reader?.classList.contains('scroll-mode')
                && document.querySelectorAll('img.reader-page').length === 1;
        }
        """
    )

    page.reload(wait_until="networkidle")
    page.wait_for_function(
        """
        () => {
            const reader = document.querySelector('.reader-container');
            const state = reader?._x_dataStack?.[0];
            return state?.viewMode === 'double'
                && !reader?.classList.contains('scroll-mode')
                && document.querySelectorAll('img.reader-page').length === 1;
        }
        """
    )

    page.goto(in_progress_reader_url, wait_until="networkidle")
    page.wait_for_selector(".reader-container")
    page.wait_for_function(
        """
        () => {
            const reader = document.querySelector('.reader-container');
            const state = reader?._x_dataStack?.[0];
            return state?.viewMode === 'single'
                && !reader?.classList.contains('scroll-mode')
                && document.querySelectorAll('img.reader-page').length > 0;
        }
        """
    )


@pytest.mark.browser
def test_reader_manga_mode_inverts_zone_navigation(page, browser_server):
    seed = browser_server["seed"]
    page.goto(f"{browser_server['base_url']}/reader/{seed['active_comic_id']}", wait_until="networkidle")

    page.wait_for_selector(".reader-container")
    page.locator(".nav-zone.center").click()
    page.locator("button[title='Settings']").click()
    page.locator("label:text('Manga Mode (m)')").locator("..").get_by_role("button").click()
    page.wait_for_timeout(250)

    page.wait_for_function(
        """
        () => {
            const reader = document.querySelector('.reader-container');
            return reader?._x_dataStack?.[0]?.readDirection === 'rtl';
        }
        """
    )

    page.locator(".nav-zone.left").click()
    page.wait_for_timeout(300)
    current_page_text = page.locator(".reader-controls .text-white.font-bold").first.text_content()
    assert current_page_text == "2"

    page.locator(".nav-zone.right").click()
    page.wait_for_timeout(300)
    current_page_text = page.locator(".reader-controls .text-white.font-bold").first.text_content()
    assert current_page_text == "1"


@pytest.mark.browser
def test_reader_manga_mode_persists_per_comic_without_leaking_to_other_books(page, browser_server):
    seed = browser_server["seed"]
    active_reader_url = f"{browser_server['base_url']}/reader/{seed['active_comic_id']}"
    in_progress_reader_url = f"{browser_server['base_url']}/reader/{seed['in_progress_comic_id']}"

    page.goto(active_reader_url, wait_until="networkidle")

    page.wait_for_selector(".reader-container")
    page.locator(".nav-zone.center").click()
    page.locator("button[title='Settings']").click()
    page.locator("label:text('Manga Mode (m)')").locator("..").get_by_role("button").click()
    page.wait_for_timeout(250)

    page.wait_for_function(
        """
        () => {
            const reader = document.querySelector('.reader-container');
            const state = reader?._x_dataStack?.[0];
            return state?.readDirection === 'rtl' && !reader?.classList.contains('scroll-mode');
        }
        """
    )

    page.reload(wait_until="networkidle")
    page.wait_for_function(
        """
        () => {
            const reader = document.querySelector('.reader-container');
            const state = reader?._x_dataStack?.[0];
            return state?.readDirection === 'rtl'
                && !reader?.classList.contains('scroll-mode')
                && document.querySelectorAll('img.reader-page').length > 0;
        }
        """
    )

    page.goto(in_progress_reader_url, wait_until="networkidle")
    page.wait_for_selector(".reader-container")
    page.wait_for_function(
        """
        () => {
            const reader = document.querySelector('.reader-container');
            const state = reader?._x_dataStack?.[0];
            return state?.readDirection === 'ltr'
                && !reader?.classList.contains('scroll-mode')
                && document.querySelectorAll('img.reader-page').length > 0;
        }
        """
    )


@pytest.mark.browser
def test_reader_goto_modal_jumps_to_requested_page(page, browser_server):
    seed = browser_server["seed"]
    page.goto(f"{browser_server['base_url']}/reader/{seed['active_comic_id']}", wait_until="networkidle")

    page.wait_for_selector(".reader-container")
    page.keyboard.press("g")
    page.wait_for_selector("text=Go to Page")

    goto_input = page.locator("input[type='number']").first
    goto_input.fill("3")
    goto_input.press("Enter")
    page.wait_for_timeout(400)

    current_page_text = page.locator(".reader-controls .text-white.font-bold").first.text_content()
    assert current_page_text == "3"
    assert page.locator("text=Go to Page").first.is_visible() is False

    session = browser_server["db_factory"]()
    try:
        progress = session.scalar(
            select(ReadingProgress).where(
                ReadingProgress.user_id == seed["user_id"],
                ReadingProgress.comic_id == seed["active_comic_id"],
            )
        )
    finally:
        session.close()

    assert progress is not None
    assert progress.current_page == 2
    assert progress.completed is True


@pytest.mark.browser
def test_reader_mobile_swipe_left_advances_page(mobile_page, browser_server):
    seed = browser_server["seed"]
    mobile_page.goto(f"{browser_server['base_url']}/reader/{seed['active_comic_id']}", wait_until="networkidle")

    mobile_page.wait_for_selector(".reader-container")
    mobile_page.locator(".reader-container").evaluate(
        """
        (element) => {
            const touchStart = new TouchEvent('touchstart', {
                bubbles: true,
                cancelable: true,
                changedTouches: [new Touch({
                    identifier: 1,
                    target: element,
                    screenX: 320,
                    screenY: 420,
                    clientX: 320,
                    clientY: 420,
                    pageX: 320,
                    pageY: 420,
                })],
            });
            const touchEnd = new TouchEvent('touchend', {
                bubbles: true,
                cancelable: true,
                changedTouches: [new Touch({
                    identifier: 1,
                    target: element,
                    screenX: 120,
                    screenY: 420,
                    clientX: 120,
                    clientY: 420,
                    pageX: 120,
                    pageY: 420,
                })],
            });
            element.dispatchEvent(touchStart);
            element.dispatchEvent(touchEnd);
        }
        """
    )
    mobile_page.wait_for_timeout(350)

    current_page_text = mobile_page.locator(".reader-controls .text-white.font-bold").first.text_content()
    assert current_page_text == "2"


@pytest.mark.browser
def test_reader_marks_comic_complete_on_last_page(page, browser_server):
    seed = browser_server["seed"]
    page.goto(f"{browser_server['base_url']}/reader/{seed['active_comic_id']}", wait_until="networkidle")

    page.wait_for_selector(".reader-container")
    page.keyboard.press("ArrowRight")
    page.keyboard.press("ArrowRight")
    page.wait_for_timeout(400)

    current_page_text = page.locator(".reader-controls .text-white.font-bold").first.text_content()
    assert current_page_text == "3"

    session = browser_server["db_factory"]()
    try:
        progress = session.scalar(
            select(ReadingProgress).where(
                ReadingProgress.user_id == seed["user_id"],
                ReadingProgress.comic_id == seed["active_comic_id"],
            )
        )
    finally:
        session.close()

    assert progress is not None
    assert progress.current_page == 2
    assert progress.completed is True


@pytest.mark.browser
def test_reader_long_view_toggle_tracks_scroll_progress_and_persists_mode(page, browser_server):
    seed = browser_server["seed"]
    page.goto(f"{browser_server['base_url']}/reader/{seed['active_comic_id']}", wait_until="networkidle")

    page.wait_for_selector(".reader-container")
    page.locator(".nav-zone.center").click()
    assert page.locator("[data-fit-mode-control]").is_visible()

    page.locator("button[title='Settings']").click()
    page.get_by_role("button", name="Long View").click()

    page.wait_for_function(
        """
        () => {
            const reader = document.querySelector('.reader-container');
            const state = reader?._x_dataStack?.[0];
            return reader?.classList.contains('scroll-mode')
                && state?.readingMode === 'scroll'
                && state?.meta?.page_count > 0
                && document.querySelectorAll('[data-scroll-page-index]').length > 0;
        }
        """
    )
    assert page.locator("[data-fit-mode-control]").is_hidden()


@pytest.mark.browser
def test_reader_long_view_mode_persists_per_comic_without_leaking_to_other_books(page, browser_server):
    seed = browser_server["seed"]
    active_reader_url = f"{browser_server['base_url']}/reader/{seed['active_comic_id']}"
    in_progress_reader_url = f"{browser_server['base_url']}/reader/{seed['in_progress_comic_id']}"

    page.goto(active_reader_url, wait_until="networkidle")

    page.wait_for_selector(".reader-container")
    page.locator(".nav-zone.center").click()
    page.locator("button[title='Settings']").click()
    page.get_by_role("button", name="Long View").click()

    page.wait_for_function(
        """
        () => {
            const reader = document.querySelector('.reader-container');
            const state = reader?._x_dataStack?.[0];
            return reader?.classList.contains('scroll-mode')
                && state?.readingMode === 'scroll'
                && state?.meta?.page_count > 0
                && document.querySelectorAll('[data-scroll-page-index]').length > 0;
        }
        """
    )

    page.reload(wait_until="networkidle")
    page.wait_for_function(
        """
        () => {
            const reader = document.querySelector('.reader-container');
            const state = reader?._x_dataStack?.[0];
            return reader?.classList.contains('scroll-mode')
                && state?.readingMode === 'scroll'
                && state?.meta?.page_count > 0
                && document.querySelectorAll('[data-scroll-page-index]').length > 0;
        }
        """
    )

    page.goto(in_progress_reader_url, wait_until="networkidle")
    page.wait_for_selector(".reader-container")
    page.wait_for_function(
        """
        () => {
            const reader = document.querySelector('.reader-container');
            const state = reader?._x_dataStack?.[0];
            return !reader?.classList.contains('scroll-mode')
                && state?.readingMode === 'paged'
                && document.querySelectorAll('img.reader-page').length > 0;
        }
        """
    )


@pytest.mark.browser
def test_reader_incognito_mode_does_not_persist_per_book_overrides(page, browser_server):
    seed = browser_server["seed"]
    active_reader_url = f"{browser_server['base_url']}/reader/{seed['active_comic_id']}"
    incognito_reader_url = f"{active_reader_url}?incognito=true"

    page.goto(incognito_reader_url, wait_until="networkidle")

    page.wait_for_selector(".reader-container")
    page.locator(".nav-zone.center").click()
    page.locator("button[title='Settings']").click()
    page.get_by_role("button", name="Long View").click()

    page.wait_for_function(
        """
        () => {
            const reader = document.querySelector('.reader-container');
            const state = reader?._x_dataStack?.[0];
            return reader?.classList.contains('scroll-mode')
                && state?.readingMode === 'scroll'
                && state?.isIncognito === true
                && document.querySelectorAll('[data-scroll-page-index]').length > 0;
        }
        """
    )

    stored_overrides = page.evaluate("() => window.parker.storage.getString('reader_comicOverrides')")
    assert stored_overrides is None

    page.goto(active_reader_url, wait_until="networkidle")
    page.wait_for_selector(".reader-container")
    page.wait_for_function(
        """
        () => {
            const reader = document.querySelector('.reader-container');
            const state = reader?._x_dataStack?.[0];
            return !reader?.classList.contains('scroll-mode')
                && state?.readingMode === 'paged'
                && document.querySelectorAll('img.reader-page').length > 0;
        }
        """
    )


@pytest.mark.browser
def test_reader_long_view_navigation_arrows_snap_between_archive_pages(page, browser_server, monkeypatch):
    monkeypatch.setattr(
        "app.api.reader.ImageService.get_page_image",
        lambda self, file_path, page_index, sharpen=False, grayscale=False, transcode_webp=False: (
            TALL_SCROLL_PAGE_BYTES,
            False,
            "image/svg+xml",
        ),
    )

    seed = browser_server["seed"]
    page.goto(f"{browser_server['base_url']}/reader/{seed['active_comic_id']}", wait_until="networkidle")

    page.wait_for_selector(".reader-container")
    page.locator(".nav-zone.center").click()
    page.locator("button[title='Settings']").click()
    page.get_by_role("button", name="Long View").click()

    page.wait_for_function(
        """
        () => {
            const reader = document.querySelector('.reader-container');
            return reader?.classList.contains('scroll-mode') && reader.scrollHeight > reader.clientHeight;
        }
        """
    )

    next_page_button = page.locator(".reader-controls button").nth(2)
    next_page_button.click()
    page.wait_for_timeout(750)
    debug_after_click = page.evaluate(
        """
        () => {
            const reader = document.querySelector('.reader-container');
            const state = reader?._x_dataStack?.[0];
            const target = document.querySelector('[data-scroll-page-index="1"]');
            return {
                currentPage: state?.currentPage,
                scrollTop: reader?.scrollTop ?? null,
                targetTop: target?.getBoundingClientRect().top ?? null,
            };
        }
        """
    )
    assert debug_after_click["currentPage"] == 1, debug_after_click
    assert debug_after_click["scrollTop"] > 500, debug_after_click
    assert debug_after_click["targetTop"] < 140, debug_after_click

    prev_page_button = page.locator(".reader-controls button").nth(1)
    prev_page_button.click()
    page.wait_for_timeout(750)
    debug_after_prev_click = page.evaluate(
        """
        () => {
            const reader = document.querySelector('.reader-container');
            const state = reader?._x_dataStack?.[0];
            const target = document.querySelector('[data-scroll-page-index="0"]');
            return {
                currentPage: state?.currentPage,
                scrollTop: reader?.scrollTop ?? null,
                targetTop: target?.getBoundingClientRect().top ?? null,
            };
        }
        """
    )
    assert debug_after_prev_click["currentPage"] == 0, debug_after_prev_click
    assert debug_after_prev_click["scrollTop"] < 50, debug_after_prev_click
    assert debug_after_prev_click["targetTop"] < 140, debug_after_prev_click


@pytest.mark.browser
def test_reader_long_view_scrubber_moves_to_selected_archive_page(page, browser_server, monkeypatch):
    monkeypatch.setattr(
        "app.api.reader.ImageService.get_page_image",
        lambda self, file_path, page_index, sharpen=False, grayscale=False, transcode_webp=False: (
            TALL_SCROLL_PAGE_BYTES,
            False,
            "image/svg+xml",
        ),
    )

    seed = browser_server["seed"]
    page.goto(f"{browser_server['base_url']}/reader/{seed['active_comic_id']}", wait_until="networkidle")

    page.wait_for_selector(".reader-container")
    page.locator(".nav-zone.center").click()
    page.locator("button[title='Settings']").click()
    page.get_by_role("button", name="Long View").click()

    page.wait_for_function(
        """
        () => {
            const reader = document.querySelector('.reader-container');
            return reader?.classList.contains('scroll-mode') && reader.scrollHeight > reader.clientHeight;
        }
        """
    )

    scrubber = page.locator("input.scrubber")
    scrubber_box = scrubber.bounding_box()
    assert scrubber_box is not None
    scrubber.click(position={"x": scrubber_box["width"] * 0.92, "y": scrubber_box["height"] / 2})

    page.wait_for_timeout(750)
    debug_after_scrub = page.evaluate(
        """
        () => {
            const reader = document.querySelector('.reader-container');
            const state = reader?._x_dataStack?.[0];
            const target = document.querySelector('[data-scroll-page-index="2"]');
            return {
                currentPage: state?.currentPage,
                scrollTop: reader?.scrollTop ?? null,
                targetTop: target?.getBoundingClientRect().top ?? null,
                scrubberValue: state?.scrubberValue ?? null,
            };
        }
        """
    )
    assert debug_after_scrub["currentPage"] == 2, debug_after_scrub
    assert debug_after_scrub["scrollTop"] > 5000, debug_after_scrub
    assert debug_after_scrub["targetTop"] < 140, debug_after_scrub
    assert int(debug_after_scrub["scrubberValue"]) == 2, debug_after_scrub


@pytest.mark.browser
def test_reader_long_view_settings_panel_stays_visible_after_scrolling(page, browser_server, monkeypatch):
    monkeypatch.setattr(
        "app.api.reader.ImageService.get_page_image",
        lambda self, file_path, page_index, sharpen=False, grayscale=False, transcode_webp=False: (
            TALL_SCROLL_PAGE_BYTES,
            False,
            "image/svg+xml",
        ),
    )

    seed = browser_server["seed"]
    page.goto(f"{browser_server['base_url']}/reader/{seed['active_comic_id']}", wait_until="networkidle")

    page.wait_for_selector(".reader-container")
    page.locator(".nav-zone.center").click()
    page.locator("button[title='Settings']").click()
    page.get_by_role("button", name="Long View").click()

    page.wait_for_function(
        """
        () => {
            const reader = document.querySelector('.reader-container');
            return reader?.classList.contains('scroll-mode') && reader.scrollHeight > reader.clientHeight;
        }
        """
    )

    page.evaluate(
        """
        () => {
            const reader = document.querySelector('.reader-container');
            reader.scrollTop = 1200;
        }
        """
    )
    page.wait_for_timeout(150)

    page.locator("button[title='Settings']").click()
    page.wait_for_function(
        """
        () => {
            const panel = document.querySelector('.settings-panel');
            const reader = document.querySelector('.reader-container');
            const state = reader?._x_dataStack?.[0];
            if (!panel || !state?.showSettings) {
                return false;
            }

            const rect = panel.getBoundingClientRect();
            return rect.top >= 0 && rect.top < window.innerHeight && rect.right <= window.innerWidth;
        }
        """
    )

    page.reload(wait_until="networkidle")
    page.wait_for_function(
        """
        () => {
            const reader = document.querySelector('.reader-container');
            const state = reader?._x_dataStack?.[0];
            return reader?.classList.contains('scroll-mode')
                && state?.readingMode === 'scroll'
                && state?.meta?.page_count > 0
                && document.querySelectorAll('[data-scroll-page-index]').length > 0;
        }
        """
    )
