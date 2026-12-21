from datetime import datetime, timedelta

import pytest
from sqlalchemy import select

from app.core.security import create_access_token, create_refresh_token
from app.models.bookmark import Bookmark
from app.models.pull_list import PullList, PullListItem
from app.models.reading_progress import ReadingProgress
from app.models.user import User
from app.services.settings_service import SettingsService


def _create_pull_list(db_factory, user_id, name, description=None):
    session = db_factory()
    try:
        pull_list = PullList(user_id=user_id, name=name, description=description)
        session.add(pull_list)
        session.commit()
        session.refresh(pull_list)
        return pull_list.id
    finally:
        session.close()


def _get_pull_list_snapshot(db_factory, name):
    session = db_factory()
    try:
        pull_list = session.scalar(select(PullList).where(PullList.name == name))
        if pull_list is None:
            return None

        items = session.scalars(
            select(PullListItem)
            .where(PullListItem.pull_list_id == pull_list.id)
            .order_by(PullListItem.sort_order)
        ).all()
        return {
            "id": pull_list.id,
            "description": pull_list.description,
            "comic_ids": [item.comic_id for item in items],
        }
    finally:
        session.close()


def _add_comic_to_pull_list(db_factory, pull_list_id, comic_id):
    session = db_factory()
    try:
        session.add(PullListItem(pull_list_id=pull_list_id, comic_id=comic_id, sort_order=0))
        session.commit()
    finally:
        session.close()


def _add_comics_to_pull_list(db_factory, pull_list_id, comic_ids):
    session = db_factory()
    try:
        for index, comic_id in enumerate(comic_ids):
            session.add(PullListItem(pull_list_id=pull_list_id, comic_id=comic_id, sort_order=index))
        session.commit()
    finally:
        session.close()


def _cover_browser_dimensions(page):
    return page.evaluate(
        """
        () => {
            const control = document.querySelector('a[title="Cover Browser"]');
            const icon = control.querySelector('svg');
            return {
                control: {
                    width: Math.round(control.getBoundingClientRect().width),
                    height: Math.round(control.getBoundingClientRect().height),
                },
                icon: {
                    width: Math.round(icon.getBoundingClientRect().width),
                    height: Math.round(icon.getBoundingClientRect().height),
                },
            };
        }
        """
    )


@pytest.mark.browser
def test_login_page_focuses_username_field_on_load(page, browser_server):
    page.goto(f"{browser_server['base_url']}/login", wait_until="networkidle")

    assert page.evaluate("() => document.activeElement?.id") == "username"


@pytest.mark.browser
def test_login_page_failed_sign_in_mentions_the_lockout(page, browser_server):
    session = browser_server["db_factory"]()
    try:
        SettingsService(session).initialize_defaults()
    finally:
        session.close()

    page.goto(f"{browser_server['base_url']}/login", wait_until="networkidle")
    page.fill("#username", "nobody-here")
    page.fill("#password", "wrong-password")
    page.locator("button[type=submit]").click()

    message = page.get_by_text("Incorrect username or password. Too many failed attempts pause sign-in for 15 minutes.")
    message.wait_for()


@pytest.mark.browser
def test_storage_helper_namespaces_and_migrates_legacy_keys_on_login_page(page, browser_server):
    page.goto(f"{browser_server['base_url']}/login", wait_until="networkidle")

    state = page.evaluate(
        """
        () => {
            localStorage.setItem('plainString', 'legacy-value');
            localStorage.setItem('jsonValue', JSON.stringify({ enabled: true }));
            localStorage.setItem('parker-fx-enabled', 'false');
            localStorage.setItem('brokenJson', 'not-json');

            const plainString = window.parker.storage.getString('plainString');
            const jsonValue = window.parker.storage.get('jsonValue', {});
            const fxEnabled = window.parker.storage.get('fx.enabled', true);
            const brokenJson = window.parker.storage.get('brokenJson', 'fallback');

            window.parker.storage.setString('plainString', 'new-value');
            window.parker.storage.set('jsonValue', { enabled: false });
            window.parker.storage.remove('brokenJson');

            return {
                plainString,
                jsonValue,
                fxEnabled,
                brokenJson,
                namespacedPlainString: localStorage.getItem('parker.plainString'),
                legacyPlainString: localStorage.getItem('plainString'),
                namespacedJsonValue: JSON.parse(localStorage.getItem('parker.jsonValue')),
                legacyJsonValue: localStorage.getItem('jsonValue'),
                namespacedFxEnabled: localStorage.getItem('parker.fx.enabled'),
                legacyFxEnabled: localStorage.getItem('parker-fx-enabled'),
                namespacedBrokenJson: localStorage.getItem('parker.brokenJson'),
                legacyBrokenJson: localStorage.getItem('brokenJson')
            };
        }
        """
    )

    assert state == {
        "plainString": "legacy-value",
        "jsonValue": {"enabled": True},
        "fxEnabled": False,
        "brokenJson": "fallback",
        "namespacedPlainString": "new-value",
        "legacyPlainString": None,
        "namespacedJsonValue": {"enabled": False},
        "legacyJsonValue": None,
        "namespacedFxEnabled": "false",
        "legacyFxEnabled": None,
        "namespacedBrokenJson": None,
        "legacyBrokenJson": None,
    }


@pytest.mark.browser
def test_login_page_cycles_static_cover_backgrounds(page, browser_server):
    session = browser_server["db_factory"]()
    try:
        service = SettingsService(session)
        service.initialize_defaults()
        service.update("ui.login_background_style", "cycling_static_covers")
    finally:
        session.close()

    page.goto(f"{browser_server['base_url']}/login", wait_until="networkidle")

    state = page.evaluate(
        """
        () => {
            const data = Alpine.$data(document.body);
            return {
                bgStyle: data.bgStyle,
                images: data.images,
                currentImage: data.currentImage,
            };
        }
        """
    )

    assert state["bgStyle"] == "cycling_static_covers"
    assert len(state["images"]) > 1
    assert "/static/img/login-covers/action-comics-1.webp" in state["images"]
    assert state["currentImage"] == state["images"][0]


@pytest.mark.browser
def test_login_next_redirect_and_logout_clears_session(page, browser_server):
    page.goto(f"{browser_server['base_url']}/login?next=/search", wait_until="networkidle")

    page.locator("#username").fill("browser-user")
    page.locator("#password").fill("browser-pass")
    page.get_by_role("button", name="Sign in").click()

    page.wait_for_url("**/search")
    page.get_by_role("heading", name="Advanced Search").wait_for()

    session_state = page.evaluate(
        """
        () => ({
            token: window.parker.storage.getString('token'),
            refreshToken: window.parker.storage.getString('refresh_token'),
            namespacedToken: localStorage.getItem(window.parker.storage.key('token')),
            namespacedRefreshToken: localStorage.getItem(window.parker.storage.key('refresh_token')),
            legacyToken: localStorage.getItem('token'),
            legacyRefreshToken: localStorage.getItem('refresh_token'),
            hasAccessCookie: document.cookie.includes('access_token=')
        })
        """
    )
    assert session_state["token"]
    assert session_state["refreshToken"]
    assert session_state["namespacedToken"] == session_state["token"]
    assert session_state["namespacedRefreshToken"] == session_state["refreshToken"]
    assert session_state["legacyToken"] is None
    assert session_state["legacyRefreshToken"] is None
    assert session_state["hasAccessCookie"] is True

    migrated_legacy_state = page.evaluate(
        """
        () => {
            localStorage.setItem('token', 'legacy-token');
            const value = window.parker.storage.getString('token');
            return {
                value,
                namespacedToken: localStorage.getItem(window.parker.storage.key('token')),
                legacyToken: localStorage.getItem('token')
            };
        }
        """
    )
    assert migrated_legacy_state == {
        "value": session_state["token"],
        "namespacedToken": session_state["token"],
        "legacyToken": None,
    }

    page.get_by_role("button", name="Logout").click()

    page.wait_for_url("**/login")
    page.get_by_role("button", name="Sign in").wait_for()

    cleared_state = page.evaluate(
        """
        () => ({
            token: window.parker.storage.getString('token'),
            refreshToken: window.parker.storage.getString('refresh_token'),
            namespacedToken: localStorage.getItem(window.parker.storage.key('token')),
            namespacedRefreshToken: localStorage.getItem(window.parker.storage.key('refresh_token')),
            legacyToken: localStorage.getItem('token'),
            legacyRefreshToken: localStorage.getItem('refresh_token'),
            hasAccessCookie: document.cookie.includes('access_token=')
        })
        """
    )
    assert cleared_state["token"] is None
    assert cleared_state["refreshToken"] is None
    assert cleared_state["namespacedToken"] is None
    assert cleared_state["namespacedRefreshToken"] is None
    assert cleared_state["legacyToken"] is None
    assert cleared_state["legacyRefreshToken"] is None
    assert cleared_state["hasAccessCookie"] is False

    legacy_migration_state = page.evaluate(
        """
        () => {
            localStorage.setItem('token', 'legacy-token');
            const value = window.parker.storage.getString('token');
            const state = {
                value,
                namespacedToken: localStorage.getItem(window.parker.storage.key('token')),
                legacyToken: localStorage.getItem('token')
            };
            window.parker.storage.remove('token');
            return state;
        }
        """
    )
    assert legacy_migration_state == {
        "value": "legacy-token",
        "namespacedToken": "legacy-token",
        "legacyToken": None,
    }


@pytest.mark.browser
def test_dashboard_social_insights_prompt_dismissal_uses_namespaced_storage(page, browser_server):
    seed = browser_server["seed"]
    session = browser_server["db_factory"]()
    try:
        user = session.get(User, seed["user_id"])
        user.social_insights_enabled = False
        session.commit()
    finally:
        session.close()

    page.goto(f"{browser_server['base_url']}/user/dashboard", wait_until="networkidle")
    page.get_by_role("heading", name="Help anonymous social rails feel more alive").wait_for()
    page.get_by_role("button", name="Not Now").click()

    state = page.evaluate(
        """
        () => ({
            helperValue: window.parker.storage.getString('dismissed_social_insights_prompt'),
            namespacedValue: localStorage.getItem('parker.dismissed_social_insights_prompt'),
            legacyValue: localStorage.getItem('dismissed_social_insights_prompt')
        })
        """
    )
    assert state == {
        "helperValue": "true",
        "namespacedValue": "true",
        "legacyValue": None,
    }

    page.reload(wait_until="networkidle")
    assert page.get_by_role("heading", name="Help anonymous social rails feel more alive").count() == 0


@pytest.mark.browser
@pytest.mark.parametrize(
    ("today", "shown"),
    [
        ("2026-12-01T12:00:00", False),
        ("2026-12-14T12:00:00", False),
        ("2026-12-15T12:00:00", True),
        ("2027-01-20T12:00:00", True),
        ("2027-02-01T12:00:00", False),
    ],
)
def test_dashboard_year_in_review_banner_starts_with_the_notification(page, browser_server, today, shown):
    # The banner appears on December 15, the same day the Year in Review notification goes out.
    page.clock.set_fixed_time(datetime.fromisoformat(today))
    page.goto(f"{browser_server['base_url']}/user/dashboard", wait_until="networkidle")
    page.get_by_role("heading", name="browser-user").wait_for()

    assert page.get_by_role("link", name="View My Review").count() == (1 if shown else 0)


@pytest.mark.browser
def test_session_refresh_resyncs_access_cookie_before_navigation(page, browser_server):
    expired_access_token = create_access_token(
        subject="browser-user",
        expires_delta=timedelta(seconds=-30),
    )
    refresh_token = create_refresh_token(subject="browser-user")

    page.goto(f"{browser_server['base_url']}/search", wait_until="networkidle")

    page.evaluate(
        """
        ({ expiredAccessToken, refreshToken }) => {
            window.parker.storage.setString('token', expiredAccessToken);
            window.parker.storage.setString('refresh_token', refreshToken);
            document.cookie = 'access_token=; path=/; max-age=0; SameSite=Lax';
        }
        """,
        {
            "expiredAccessToken": expired_access_token,
            "refreshToken": refresh_token,
        },
    )

    refreshed_token = page.evaluate(
        """
        async () => {
            await window.parker.auth.refreshSession({ force: true });
            return window.parker.storage.getString('token');
        }
        """
    )

    session_state = page.evaluate(
        """
        () => ({
            token: window.parker.storage.getString('token'),
            refreshToken: window.parker.storage.getString('refresh_token'),
            hasAccessCookie: document.cookie.includes('access_token=')
        })
        """
    )
    assert refreshed_token != expired_access_token
    assert session_state["token"] == refreshed_token
    assert session_state["refreshToken"]
    assert session_state["hasAccessCookie"] is True


@pytest.mark.browser
def test_navigation_click_continues_when_preflight_refresh_hangs(page, browser_server):
    expired_access_token = create_access_token(
        subject="browser-user",
        expires_delta=timedelta(seconds=-30),
    )
    refresh_token = create_refresh_token(subject="browser-user")
    stalled_refresh_routes = []

    page.route("**/api/auth/refresh", lambda route: stalled_refresh_routes.append(route))
    page.goto(f"{browser_server['base_url']}/search", wait_until="networkidle")

    page.evaluate(
        """
        ({ expiredAccessToken, refreshToken }) => {
            window.parker.auth.navigationRefreshTimeoutMs = 50;
            window.parker.storage.setString('token', expiredAccessToken);
            window.parker.storage.setString('refresh_token', refreshToken);
            window.parker.storage.setString('lastActivityAt', String(Math.floor(Date.now() / 1000)));
            document.cookie = 'access_token=; path=/; max-age=0; SameSite=Lax';
        }
        """,
        {
            "expiredAccessToken": expired_access_token,
            "refreshToken": refresh_token,
        },
    )

    page.get_by_role("navigation").get_by_role("link", name="Parker").click()

    page.wait_for_url(f"{browser_server['base_url']}/")
    page.get_by_role("heading", name="Home").wait_for()
    assert stalled_refresh_routes


@pytest.mark.browser
def test_selecting_comic_cards_skips_navigation_refresh(page, browser_server):
    seed = browser_server["seed"]
    expired_access_token = create_access_token(
        subject="browser-user",
        expires_delta=timedelta(seconds=-30),
    )
    refresh_token = create_refresh_token(subject="browser-user")
    volume_url = f"{browser_server['base_url']}/volumes/{seed['volume_id']}"

    page.route("**/api/auth/refresh", lambda route: None)
    page.goto(volume_url, wait_until="networkidle")
    first = page.locator(f'[data-selection-card][data-comic-id="{seed["completed_comic_id"]}"]')
    second = page.locator(f'[data-selection-card][data-comic-id="{seed["active_comic_id"]}"]')
    first.wait_for()

    page.evaluate(
        """
        ({ expiredAccessToken, refreshToken }) => {
            window.parker.auth.navigationRefreshTimeoutMs = 50;
            window.parker.storage.setString('token', expiredAccessToken);
            window.parker.storage.setString('refresh_token', refreshToken);
            window.parker.storage.setString('lastActivityAt', String(Math.floor(Date.now() / 1000)));
        }
        """,
        {
            "expiredAccessToken": expired_access_token,
            "refreshToken": refresh_token,
        },
    )

    first.get_by_test_id("comic-select-toggle").click()
    second.locator("a").first.click()
    page.wait_for_timeout(300)

    assert page.url == volume_url
    assert page.evaluate("Alpine.store('batch').count") == 2


@pytest.mark.browser
def test_login_after_stale_idle_session_keeps_new_session(page, browser_server):
    page.goto(f"{browser_server['base_url']}/login?next=/search", wait_until="networkidle")

    # A session that ended without clearSession (e.g. the access cookie expired
    # and the server redirected to /login) leaves an old activity timestamp behind.
    page.evaluate(
        """
        () => {
            const staleActivityAt = Math.floor(Date.now() / 1000) - (3 * 60 * 60);
            window.parker.storage.setString('token', 'old-token');
            window.parker.storage.setString('refresh_token', 'old-refresh-token');
            window.parker.storage.setString('lastActivityAt', String(staleActivityAt));
        }
        """
    )

    page.locator("#username").fill("browser-user")
    page.locator("#password").fill("browser-pass")
    page.get_by_role("button", name="Sign in").click()

    page.wait_for_url("**/search")
    page.get_by_role("heading", name="Advanced Search").wait_for()

    session_state = page.evaluate(
        """
        () => ({
            token: window.parker.storage.getString('token'),
            refreshToken: window.parker.storage.getString('refresh_token'),
            idleExpired: window.parker.auth.isIdleExpired(),
            hasAccessCookie: document.cookie.includes('access_token=')
        })
        """
    )
    assert session_state["token"] not in (None, "old-token")
    assert session_state["refreshToken"] not in (None, "old-refresh-token")
    assert session_state["idleExpired"] is False
    assert session_state["hasAccessCookie"] is True


@pytest.mark.browser
def test_idle_session_clears_instead_of_refreshing(page, browser_server):
    expired_access_token = create_access_token(
        subject="browser-user",
        expires_delta=timedelta(seconds=-30),
    )
    refresh_token = create_refresh_token(subject="browser-user")

    page.goto(f"{browser_server['base_url']}/search", wait_until="networkidle")

    error_message = page.evaluate(
        """
        async ({ expiredAccessToken, refreshToken }) => {
            const staleActivityAt = Math.floor(Date.now() / 1000) - window.parker.auth.idleTimeoutSeconds - 10;
            window.parker.storage.setString('token', expiredAccessToken);
            window.parker.storage.setString('refresh_token', refreshToken);
            window.parker.storage.setString('lastActivityAt', String(staleActivityAt));
            document.cookie = 'access_token=; path=/; max-age=0; SameSite=Lax';

            try {
                await window.parker.auth.refreshSession({ force: true });
            } catch (error) {
                return error.message;
            }
            return null;
        }
        """,
        {
            "expiredAccessToken": expired_access_token,
            "refreshToken": refresh_token,
        },
    )

    session_state = page.evaluate(
        """
        () => ({
            token: window.parker.storage.getString('token'),
            refreshToken: window.parker.storage.getString('refresh_token'),
            lastActivityAt: window.parker.storage.getString('lastActivityAt'),
            hasAccessCookie: document.cookie.includes('access_token=')
        })
        """
    )
    assert error_message == "Session idle timeout"
    assert session_state == {
        "token": None,
        "refreshToken": None,
        "lastActivityAt": None,
        "hasAccessCookie": False,
    }


@pytest.mark.browser
def test_saved_search_can_be_reapplied_from_load_menu(page, browser_server):
    seed = browser_server["seed"]
    page.goto(f"{browser_server['base_url']}/search", wait_until="networkidle")

    page.get_by_role("heading", name="Advanced Search").wait_for()

    first_rule = page.locator(".space-y-4 > div").first
    first_rule.locator("select").nth(0).select_option("title")
    rule_input = first_rule.locator("input[x-model='rule.value'][type='text']")
    rule_input.fill(seed["in_progress_comic_title"])

    page.get_by_role("button", name="Save").click()
    page.get_by_role("heading", name="Save Configuration").wait_for()

    page.locator("input[placeholder=\"e.g. 'Alan Moore 80s'\"]").fill("Browser Reapply Search")
    page.get_by_role("button", name="Save to Search Menu").click()

    rule_input.fill(seed["completed_comic_title"])
    page.get_by_role("button", name="Search Comics").click()
    page.locator("div[x-show='hasSearched']").wait_for()
    page.locator("p.text-sm.text-gray-400").filter(has_text=seed["completed_comic_title"]).first.wait_for()

    page.get_by_role("button", name="Load").click()
    saved_row = page.locator("div.cursor-pointer").filter(has_text="Browser Reapply Search").first
    saved_row.wait_for()
    saved_row.click()

    page.wait_for_function(
        f"""
        () => {{
            const input = document.querySelector("input[x-model='rule.value'][type='text']");
            return input && input.value === {seed["in_progress_comic_title"]!r};
        }}
        """
    )
    reapplied_result = page.locator("p.text-sm.text-gray-400").filter(has_text=seed["in_progress_comic_title"]).first
    reapplied_result.wait_for()
    assert reapplied_result.is_visible()


@pytest.mark.browser
def test_comic_detail_add_to_existing_pull_list_then_edit_and_remove_item(page, browser_server):
    seed = browser_server["seed"]
    list_name = "Browser Detail List"
    updated_name = "Browser Detail List Updated"
    updated_description = "Edited from a browser flow test"
    pull_list_id = _create_pull_list(browser_server["db_factory"], seed["user_id"], list_name)

    page.goto(f"{browser_server['base_url']}/comics/{seed['active_comic_id']}", wait_until="networkidle")

    page.get_by_role("heading", name=f"{seed['series_name']} #{seed['active_comic_number']}").wait_for()
    assert page.locator("[data-stack-membership]").count() == 1
    assert page.locator("[data-stack-membership]").is_hidden()
    page.get_by_role("button", name="Add to Stack").click()

    page.get_by_role("heading", name="Add to Stack").wait_for()
    page.get_by_role("button", name=list_name).click()

    page.wait_for_selector("text=Added to stack!")
    page.locator("[data-stack-membership]").wait_for()
    assert page.locator("[data-stack-membership]").text_content().strip() == "(in 1 stack)"

    created_list = _get_pull_list_snapshot(browser_server["db_factory"], list_name)
    assert created_list is not None
    assert seed["active_comic_id"] in created_list["comic_ids"]

    page.goto(f"{browser_server['base_url']}/pull-lists/{pull_list_id}", wait_until="networkidle")
    page.wait_for_url(f"**/stacks/{pull_list_id}")

    page.get_by_role("heading", name=list_name).wait_for()
    page.wait_for_selector(f"text={seed['active_comic_title']}")

    page.locator("button[title='Edit Stack Details']").click()
    page.get_by_role("heading", name="Edit Stack").wait_for()
    edit_name_input = page.locator(".fixed.inset-0.z-50 input[x-ref='editNameInput']").first
    edit_name_input.fill(updated_name)
    edit_desc_input = page.locator(".fixed.inset-0.z-50 input").nth(1)
    edit_desc_input.fill(updated_description)
    page.locator(".fixed.inset-0.z-50").get_by_role("button", name="Save").click()

    page.wait_for_selector("text=Stack updated")
    page.get_by_role("heading", name=updated_name).wait_for()
    updated_list = _get_pull_list_snapshot(browser_server["db_factory"], updated_name)
    assert updated_list is not None
    assert updated_list["description"] == updated_description

    page.locator("button[title='Remove']").click()
    page.get_by_role("heading", name="Remove Item?").wait_for()
    page.wait_for_function(
        """
        () => {
            const active = document.activeElement;
            return !!active && active.tagName === 'BUTTON' && active.textContent.trim() === 'Remove';
        }
        """
    )
    page.keyboard.press("Enter")

    page.wait_for_selector("text=Stack is empty. Go browse and add some comics!")
    cleared_list = _get_pull_list_snapshot(browser_server["db_factory"], updated_name)
    assert cleared_list is not None
    assert cleared_list["comic_ids"] == []


@pytest.mark.browser
def test_stack_detail_reorder_saves_sortable_update_without_on_end(page, browser_server):
    seed = browser_server["seed"]
    list_name = "Browser Reorder Stack"
    pull_list_id = _create_pull_list(browser_server["db_factory"], seed["user_id"], list_name)
    initial_order = [
        seed["completed_comic_id"],
        seed["active_comic_id"],
        seed["in_progress_comic_id"],
    ]
    target_order = [
        seed["in_progress_comic_id"],
        seed["completed_comic_id"],
        seed["active_comic_id"],
    ]
    _add_comics_to_pull_list(browser_server["db_factory"], pull_list_id, initial_order)

    page.goto(f"{browser_server['base_url']}/stacks/{pull_list_id}", wait_until="networkidle")

    page.get_by_role("heading", name=list_name).wait_for()
    page.wait_for_function("() => document.querySelectorAll('#sortable-list > [data-id]').length === 3")
    page.wait_for_function(
        """
        () => {
            const list = document.querySelector('#sortable-list');
            return !!list && !!Alpine.$data(list.closest('[x-data]')).sortable;
        }
        """
    )
    rendered_order = page.locator("#sortable-list > [data-id]").evaluate_all(
        "(rows) => rows.map((row) => Number(row.dataset.id))"
    )
    assert rendered_order == initial_order
    action_heights = page.evaluate(
        """
        () => {
            const startReading = document.querySelector('a[x-ref="startReadingLink"]');
            const coverBrowser = document.querySelector('a[title="Cover Browser"]');
            const editStack = document.querySelector('button[title="Edit Stack Details"]');
            return {
                startReading: Math.round(startReading.getBoundingClientRect().height),
                coverBrowser: Math.round(coverBrowser.getBoundingClientRect().height),
                editStack: Math.round(editStack.getBoundingClientRect().height),
            };
        }
        """
    )
    assert action_heights == {"startReading": 40, "coverBrowser": 48, "editStack": 48}
    action_backgrounds = page.evaluate(
        """
        () => {
            const coverBrowser = document.querySelector('a[title="Cover Browser"]');
            const editStack = document.querySelector('button[title="Edit Stack Details"]');
            return {
                coverBrowser: getComputedStyle(coverBrowser).backgroundColor,
                editStack: getComputedStyle(editStack).backgroundColor,
            };
        }
        """
    )
    assert action_backgrounds == {
        "coverBrowser": "rgba(0, 0, 0, 0)",
        "editStack": "rgba(0, 0, 0, 0)",
    }
    sortable_options = page.evaluate(
        """
        () => {
            const list = document.querySelector('#sortable-list');
            const component = Alpine.$data(list.closest('[x-data]'));
            return {
                hasOnEnd: typeof component.sortable.option('onEnd') === 'function',
                hasOnUpdate: typeof component.sortable.option('onUpdate') === 'function',
            };
        }
        """
    )
    assert sortable_options == {"hasOnEnd": False, "hasOnUpdate": True}

    page.evaluate(
        """
        ({ targetOrder }) => {
            const list = document.querySelector('#sortable-list');
            const component = Alpine.$data(list.closest('[x-data]'));

            const rowsById = new Map(
                Array.from(list.querySelectorAll(':scope > [data-id]'))
                    .map((row) => [Number(row.dataset.id), row])
            );

            for (const id of targetOrder) {
                list.appendChild(rowsById.get(id));
            }

            component.sortable.option('onUpdate')();
        }
        """,
        {"targetOrder": target_order},
    )

    page.wait_for_timeout(1000)
    reorder_state = page.evaluate(
        """
        (targetOrder) => {
            const list = document.querySelector('#sortable-list');
            const component = Alpine.$data(list.closest('[x-data]'));
            const domOrder = Array.from(list.querySelectorAll(':scope > [data-id]'))
                .map((row) => Number(row.dataset.id));

            return {
                domOrder,
                startHref: component.$refs.startReadingLink?.href || '',
                targetOrder,
            };
        }
        """,
        target_order,
    )
    assert reorder_state == {
        "domOrder": target_order,
        "startHref": f"{browser_server['base_url']}/reader/{target_order[0]}?context_type=pull_list&context_id={pull_list_id}",
        "targetOrder": target_order,
    }
    start_link = page.locator("a").filter(has_text="Continue").first.get_attribute("href")
    assert start_link is not None
    assert f"/reader/{target_order[0]}" in start_link

    page.locator("a[title='Cover Browser']").click()
    page.wait_for_url(f"**/browse/pull_list/{pull_list_id}?start_comic_id=0")
    page.locator(".browser-container .font-bold", has_text="Stack").wait_for()

    reordered_list = _get_pull_list_snapshot(browser_server["db_factory"], list_name)
    assert reordered_list is not None
    assert reordered_list["comic_ids"] == target_order


@pytest.mark.browser
def test_stack_cover_browser_control_matches_reading_list(page, browser_server):
    seed = browser_server["seed"]
    pull_list_id = _create_pull_list(browser_server["db_factory"], seed["user_id"], "Cover Browser Size Stack")
    _add_comic_to_pull_list(browser_server["db_factory"], pull_list_id, seed["active_comic_id"])

    page.goto(f"{browser_server['base_url']}/stacks/{pull_list_id}", wait_until="networkidle")
    page.get_by_role("heading", name="Cover Browser Size Stack").wait_for()
    stack_dimensions = _cover_browser_dimensions(page)

    page.goto(
        f"{browser_server['base_url']}/reading-lists/{seed['reading_list_id']}",
        wait_until="networkidle",
    )
    page.get_by_role("heading", name=seed["reading_list_name"]).wait_for()
    reading_list_dimensions = _cover_browser_dimensions(page)

    assert stack_dimensions == reading_list_dimensions == {
        "control": {"width": 48, "height": 48},
        "icon": {"width": 32, "height": 32},
    }


@pytest.mark.browser
def test_comic_detail_shows_existing_stack_membership(page, browser_server):
    seed = browser_server["seed"]
    pull_list_id = _create_pull_list(browser_server["db_factory"], seed["user_id"], "Already Stacked")
    _add_comic_to_pull_list(browser_server["db_factory"], pull_list_id, seed["active_comic_id"])
    console_errors = []
    page_errors = []

    page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)
    page.on("pageerror", lambda exc: page_errors.append(str(exc)))

    page.goto(f"{browser_server['base_url']}/comics/{seed['active_comic_id']}", wait_until="networkidle")

    page.get_by_role("heading", name=f"{seed['series_name']} #{seed['active_comic_number']}").wait_for()
    assert page.locator("[data-stack-membership]").text_content().strip() == "(in 1 stack)"
    assert not [
        error
        for error in console_errors + page_errors
        if "stack_membership_count" in error
    ]


@pytest.mark.browser
def test_comic_detail_file_info_moves_to_bottom_on_mobile(page, browser_server):
    seed = browser_server["seed"]
    page.set_viewport_size({"width": 375, "height": 900})

    page.goto(f"{browser_server['base_url']}/comics/{seed['active_comic_id']}", wait_until="networkidle")

    title = page.get_by_role("heading", name=f"{seed['series_name']} #{seed['active_comic_number']}")
    tags_heading = page.get_by_role("heading", name="Tags")
    file_info_heading = page.get_by_role("heading", name="File Info")
    title.wait_for()
    tags_heading.wait_for()
    file_info_heading.wait_for()

    title_box = title.bounding_box()
    tags_box = tags_heading.bounding_box()
    file_info_box = file_info_heading.bounding_box()

    assert title_box is not None
    assert tags_box is not None
    assert file_info_box is not None
    assert file_info_box["y"] > title_box["y"]
    assert file_info_box["y"] > tags_box["y"]


@pytest.mark.browser
def test_comic_detail_completed_issue_shows_read_again(page, browser_server):
    seed = browser_server["seed"]

    page.goto(f"{browser_server['base_url']}/comics/{seed['completed_comic_id']}", wait_until="networkidle")

    page.get_by_role("heading", name=f"{seed['series_name']} #{seed['completed_comic_number']}").wait_for()
    page.get_by_role("link", name="Read Again").wait_for()


@pytest.mark.browser
def test_comic_detail_bookmarks_launch_reader_detour(page, browser_server):
    seed = browser_server["seed"]
    session = browser_server["db_factory"]()
    try:
        session.add(
            Bookmark(
                user_id=seed["user_id"],
                comic_id=seed["in_progress_comic_id"],
                page_index=0,
                label="Opening beat",
            )
        )
        session.commit()
    finally:
        session.close()

    page.goto(f"{browser_server['base_url']}/comics/{seed['in_progress_comic_id']}", wait_until="networkidle")

    page.get_by_role("heading", name=f"{seed['series_name']} #{seed['in_progress_comic_number']}").wait_for()
    page.get_by_role("heading", name="Bookmarks").wait_for()
    page.locator("[data-detail-bookmark-link]").first.click()

    page.wait_for_url(f"**/reader/{seed['in_progress_comic_id']}**")
    page.wait_for_selector("[data-bookmark-detour]")
    assert page.locator(".reader-controls .text-white.font-bold").first.text_content() == "1"
    assert page.locator("[data-bookmark-detour-return]").text_content().strip() == "Return to page 2"

    page.keyboard.press("ArrowRight")
    page.wait_for_timeout(300)
    page.keyboard.press("ArrowRight")
    page.wait_for_timeout(300)
    assert page.locator(".reader-controls .text-white.font-bold").first.text_content() == "3"

    session = browser_server["db_factory"]()
    try:
        progress = session.scalar(
            select(ReadingProgress).where(
                ReadingProgress.user_id == seed["user_id"],
                ReadingProgress.comic_id == seed["in_progress_comic_id"],
            )
        )
    finally:
        session.close()

    assert progress is not None
    assert progress.current_page == 1


@pytest.mark.browser
def test_reader_preferences_persist_across_reload(page, browser_server):
    seed = browser_server["seed"]
    page.goto(f"{browser_server['base_url']}/reader/{seed['active_comic_id']}", wait_until="networkidle")

    page.locator(".reader-container").wait_for()
    page.locator(".nav-zone.center").click()
    page.wait_for_selector(".reader-toolbar")

    page.keyboard.press("d")
    page.keyboard.press("m")
    page.keyboard.press("h")
    page.locator(".reader-controls select").select_option("width")

    page.reload(wait_until="networkidle")
    page.locator(".reader-container").wait_for()

    page.wait_for_function(
        """
        () => {
            const reader = document.querySelector('.reader-container');
            const state = reader?._x_dataStack?.[0];
            return state?.viewMode === 'double'
                && state?.readDirection === 'rtl'
                && state?.fitMode === 'width'
                && state?.uiLocked === true;
        }
        """
    )

    state = page.evaluate(
        """
        () => {
            const reader = document.querySelector('.reader-container');
            const value = reader?._x_dataStack?.[0];
            return {
                viewMode: value?.viewMode,
                readDirection: value?.readDirection,
                fitMode: value?.fitMode,
                uiLocked: value?.uiLocked
            };
        }
        """
    )
    assert state == {
        "viewMode": "double",
        "readDirection": "rtl",
        "fitMode": "width",
        "uiLocked": True,
    }
