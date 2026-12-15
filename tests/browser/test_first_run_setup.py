import json
from urllib.parse import urlparse

import pytest

from app.models.library import Library
from app.models.library_root import LibraryRoot
from app.models.user import User
from app.services.scan_manager import scan_manager


def _set_superuser(browser_server, value: bool) -> None:
    session = browser_server["db_factory"]()
    try:
        session.get(User, browser_server["seed"]["user_id"]).is_superuser = value
        session.commit()
    finally:
        session.close()


def _empty_home_rails(page) -> None:
    # Fail every rail request so Home has nothing to show, as on a new server.
    for pattern in ("**/api/home/**", "**/api/series/**", "**/api/smart-lists/**"):
        page.route(pattern, lambda route: route.fulfill(status=503, body=""))


def _fulfill_json(route, payload) -> None:
    route.fulfill(status=200, content_type="application/json", body=json.dumps(payload))


def _is_library_list(url: str) -> bool:
    return urlparse(url).path == "/api/libraries/"


def _library_payload(*, last_scanned=None, issues=0) -> dict:
    return {
        "id": 7,
        "name": "Marvel",
        "path": "/comics/Marvel",
        "roots": [{"id": 1, "path": "/comics/Marvel", "is_active": True}],
        "last_scanned": last_scanned,
        "is_scanning": False,
        "stats": {"series": 0, "issues": issues},
    }


@pytest.mark.browser
def test_home_welcomes_admin_with_no_libraries(page, browser_server):
    _set_superuser(browser_server, True)
    _empty_home_rails(page)
    page.route(_is_library_list, lambda route: _fulfill_json(route, []))

    try:
        page.goto(f"{browser_server['base_url']}/", wait_until="networkidle")

        setup = page.locator("[data-home-setup]")
        setup.get_by_role("heading", name="Welcome to Parker!").wait_for()
        assert setup.get_attribute("data-setup-state") == "no_libraries"
        assert setup.get_by_role("link", name="Add your first Library").get_attribute("href").endswith("/admin/libraries?add=1")
    finally:
        _set_superuser(browser_server, False)


@pytest.mark.browser
def test_home_scans_a_new_library_and_explains_an_empty_result(page, browser_server):
    state = {"scan_requests": 0}

    def fulfill_libraries(route):
        if state["scan_requests"]:
            _fulfill_json(route, [_library_payload(last_scanned="2026-12-14T09:00:00Z")])
        else:
            _fulfill_json(route, [_library_payload()])

    def fulfill_scan(route):
        state["scan_requests"] += 1
        _fulfill_json(route, {"status": "queued", "job_id": 41, "message": "Scan queued"})

    _set_superuser(browser_server, True)
    _empty_home_rails(page)
    page.route(_is_library_list, fulfill_libraries)
    page.route("**/api/libraries/7/scan*", fulfill_scan)
    page.route("**/api/jobs/status/41", lambda route: _fulfill_json(route, {"id": 41, "status": "completed"}))

    try:
        page.goto(f"{browser_server['base_url']}/", wait_until="networkidle")

        setup = page.locator("[data-home-setup]")
        setup.get_by_role("heading", name="Ready to scan").wait_for()
        setup.get_by_text("Parker hasn't looked inside Marvel yet.").wait_for()
        setup.get_by_role("button", name="Scan now").click()

        setup.get_by_role("heading", name="Scanning your comics...").wait_for()
        assert state["scan_requests"] == 1

        # When the job finishes Home reloads and explains that nothing was found.
        page.get_by_role("heading", name="No comics found").wait_for(timeout=15000)
        page.locator("[data-home-setup]").get_by_text("/comics/Marvel").wait_for()
    finally:
        _set_superuser(browser_server, False)


@pytest.mark.browser
def test_home_tells_readers_when_no_libraries_are_shared(page, browser_server):
    _empty_home_rails(page)
    page.route(_is_library_list, lambda route: _fulfill_json(route, []))

    page.goto(f"{browser_server['base_url']}/", wait_until="networkidle")

    setup = page.locator("[data-home-setup]")
    setup.get_by_role("heading", name="No libraries yet").wait_for()
    assert setup.get_by_role("link", name="Add your first Library").is_hidden()


@pytest.mark.browser
def test_creating_a_library_offers_to_scan_it(page, browser_server, tmp_path, monkeypatch):
    calls: list[tuple[int, bool]] = []

    def fake_add_task(library_id: int, force: bool = False) -> dict:
        calls.append((library_id, force))
        return {"status": "queued", "job_id": len(calls), "message": "Scan queued"}

    monkeypatch.setattr(scan_manager, "add_task", fake_add_task)
    name = f"First Run {tmp_path.name}"
    library_path = tmp_path / "comics"
    library_path.mkdir()
    _set_superuser(browser_server, True)

    try:
        page.goto(f"{browser_server['base_url']}/admin/libraries", wait_until="networkidle")
        page.get_by_role("button", name="+ Add Library").click()
        page.get_by_placeholder("e.g. DC Comics").fill(name)
        page.get_by_placeholder("/comics/dc").fill(str(library_path))
        page.get_by_role("button", name="Create Library").click()

        dialog = page.locator('[x-data="globalDialog()"]')
        dialog.get_by_text(f'Parker hasn\'t looked inside "{name}" yet.').wait_for()
        dialog.get_by_role("button", name="Scan Now").click()

        page.get_by_text("Scan started").wait_for()
        session = browser_server["db_factory"]()
        try:
            library_id = session.query(Library.id).filter(Library.name == name).scalar()
        finally:
            session.close()
        assert calls == [(library_id, False)]
    finally:
        _set_superuser(browser_server, False)
        session = browser_server["db_factory"]()
        try:
            library = session.query(Library).filter(Library.name == name).first()
            if library is not None:
                session.query(LibraryRoot).filter(LibraryRoot.library_id == library.id).delete()
                session.delete(library)
                session.commit()
        finally:
            session.close()


def test_add_link_opens_the_dialog_and_names_the_library_from_its_folder(page, browser_server):
    _set_superuser(browser_server, True)
    try:
        page.goto(f"{browser_server['base_url']}/admin/libraries?add=1", wait_until="networkidle")

        page.get_by_role("heading", name="Add New Library").wait_for()
        assert "add=1" not in page.url

        path_input = page.get_by_placeholder("/comics/dc")
        name_input = page.get_by_placeholder("e.g. DC Comics")
        path_input.fill("/comics/Marvel Comics/")
        path_input.dispatch_event("change")
        assert name_input.input_value() == "Marvel Comics"

        # Another folder replaces a filled-in name, but never one the admin typed.
        path_input.fill(r"D:\Comics\Image")
        path_input.dispatch_event("change")
        assert name_input.input_value() == "Image"
        name_input.fill("My Pulls")
        path_input.fill("/comics/dc")
        path_input.dispatch_event("change")
        assert name_input.input_value() == "My Pulls"

        reading_lists = page.get_by_text("Reading lists", exact=True)
        assert not reading_lists.is_visible()
        page.get_by_role("button", name="Advanced options").click()
        reading_lists.wait_for()
    finally:
        _set_superuser(browser_server, False)
