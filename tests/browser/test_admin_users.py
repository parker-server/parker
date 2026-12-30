from datetime import datetime, timedelta, timezone

import pytest

from app.core.security import get_password_hash
from app.models.library import Library
from app.models.library_root import LibraryRoot
from app.models.user import User
from tests.factories import create_library_with_root


@pytest.mark.browser
def test_admin_add_user_library_labels_and_select_all(page, browser_server, tmp_path):
    session = browser_server["db_factory"]()
    try:
        user = session.get(User, browser_server["seed"]["user_id"])
        user.is_superuser = True
        extra_library = create_library_with_root(session, "Select All Extra Library", str(tmp_path))
        session.commit()
        extra_library_id = extra_library.id
    finally:
        session.close()

    try:
        page.goto(f"{browser_server['base_url']}/admin/users", wait_until="networkidle")
        page.get_by_role("button", name="+ Add User").click()

        library_checkbox = page.get_by_role("checkbox", name="Browser Test Library").locator("visible=true")
        extra_checkbox = page.get_by_role("checkbox", name="Select All Extra Library").locator("visible=true")
        select_all = page.locator("[data-select-all-libraries]:visible input")
        library_checkbox.wait_for()

        # Clicking the library name toggles its checkbox.
        page.locator("label:visible").filter(has_text="Browser Test Library").locator("span").click()
        assert library_checkbox.is_checked()
        assert not extra_checkbox.is_checked()
        assert select_all.evaluate("(el) => el.indeterminate") is True
        assert not select_all.is_checked()

        select_all.click()
        assert library_checkbox.is_checked()
        assert extra_checkbox.is_checked()
        assert select_all.is_checked()
        assert select_all.evaluate("(el) => el.indeterminate") is False

        select_all.click()
        assert not library_checkbox.is_checked()
        assert not extra_checkbox.is_checked()
        assert not select_all.is_checked()
    finally:
        session = browser_server["db_factory"]()
        try:
            session.query(LibraryRoot).filter(LibraryRoot.library_id == extra_library_id).delete(
                synchronize_session=False
            )
            session.query(Library).filter(Library.id == extra_library_id).delete(synchronize_session=False)
            session.commit()
        finally:
            session.close()


@pytest.mark.browser
def test_admin_unlocks_locked_out_user(page, browser_server):
    session = browser_server["db_factory"]()
    try:
        session.get(User, browser_server["seed"]["user_id"]).is_superuser = True
        locked_user = User(
            username="locked-browser-user",
            email="locked-browser@example.com",
            hashed_password=get_password_hash("password123"),
            failed_login_count=0,
            locked_until=datetime.now(timezone.utc) + timedelta(minutes=10),
        )
        session.add(locked_user)
        session.commit()
        locked_user_id = locked_user.id
    finally:
        session.close()

    try:
        page.goto(f"{browser_server['base_url']}/admin/users", wait_until="networkidle")
        row = page.locator("tr").filter(has_text="locked-browser-user")
        badge = row.locator("[data-user-locked]")
        badge.wait_for()
        assert badge.inner_text().startswith("Locked until")

        row.get_by_role("button", name="Unlock").click()
        badge.wait_for(state="hidden")
        assert not row.get_by_role("button", name="Unlock").is_visible()

        session = browser_server["db_factory"]()
        try:
            assert session.get(User, locked_user_id).locked_until is None
        finally:
            session.close()
    finally:
        session = browser_server["db_factory"]()
        try:
            session.query(User).filter(User.id == locked_user_id).delete(synchronize_session=False)
            session.commit()
        finally:
            session.close()
