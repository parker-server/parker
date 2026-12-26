import zipfile
from pathlib import Path
from unittest.mock import patch

import app  # noqa: F401  # Ensure optional Pillow codecs register before creating fixtures.
from PIL import Image, ImageDraw

from app.api.reader import natural_sort_key
from app.core.security import get_password_hash
from app.models.collection import Collection, CollectionItem
from app.models.comic import Volume
from app.models.pull_list import PullList, PullListItem
from app.models.reading_list import ReadingList, ReadingListItem
from app.models.series import Series
from app.models.user import User
from app.services.archive import ARCHIVE_PAGE_ORDER_VERSION
from tests.factories import create_comic, create_library_with_root


def _create_graph(db, *, lib_name: str, series_name: str, volume_number: int = 1):
    library = create_library_with_root(db, lib_name, f"/tmp/{lib_name}")
    series = Series(name=series_name, library=library)
    volume = Volume(series=series, volume_number=volume_number)
    db.add_all([series, volume])
    db.flush()
    return library, series, volume


def _add_comic(db, volume: Volume, *, number: str, title: str, **kwargs):
    kwargs.setdefault("filename", f"{title.replace(' ', '-')}.cbz")
    file_path = kwargs.pop("file_path", None)
    root = volume.series.library.active_root
    if file_path is not None:
        # Real archive on disk: point the root at its containing directory
        # so relative_path + root.path reconstructs the real absolute path.
        archive = Path(file_path)
        root.path = str(archive.parent)
        db.flush()
        relative_path = archive.name
    else:
        relative_path = kwargs["filename"]
    return create_comic(db, volume, root, relative_path, number=number, title=title, **kwargs)


def _write_jxl_page(path: Path, accent: tuple[int, int, int]) -> None:
    image = Image.new("RGB", (48, 72), (245, 245, 245))
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, 47, 23), fill=accent)
    draw.rectangle((0, 24, 47, 47), fill=(32, 64, 128))
    draw.rectangle((0, 48, 47, 71), fill=(220, 80, 80))
    image.save(path, format="JXL")


def _write_avif_page(path: Path, accent: tuple[int, int, int]) -> None:
    image = Image.new("RGB", (48, 72), (245, 245, 245))
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, 47, 23), fill=accent)
    draw.rectangle((0, 24, 47, 47), fill=(48, 84, 160))
    draw.rectangle((0, 48, 47, 71), fill=(200, 64, 112))
    image.save(path, format="AVIF")


def _build_jxl_cbz(tmp_path: Path) -> Path:
    first_page = tmp_path / "01_cover.jxl"
    second_page = tmp_path / "02_story.jxl"
    archive_path = tmp_path / "sample-jxl.cbz"

    _write_jxl_page(first_page, (24, 160, 96))
    _write_jxl_page(second_page, (192, 120, 32))

    with zipfile.ZipFile(archive_path, "w") as archive:
        archive.write(first_page, arcname=first_page.name)
        archive.write(second_page, arcname=second_page.name)

    return archive_path


def _build_avif_cbz(tmp_path: Path) -> Path:
    first_page = tmp_path / "01_cover.avif"
    second_page = tmp_path / "02_story.avif"
    archive_path = tmp_path / "sample-avif.cbz"

    _write_avif_page(first_page, (16, 148, 92))
    _write_avif_page(second_page, (176, 112, 40))

    with zipfile.ZipFile(archive_path, "w") as archive:
        archive.write(first_page, arcname=first_page.name)
        archive.write(second_page, arcname=second_page.name)

    return archive_path


def test_reader_natural_sort_key():
    values = ["10", "2", "10a", "1"]
    assert sorted(values, key=natural_sort_key) == ["1", "2", "10", "10a"]


def test_reader_init_default_volume_reverse_and_page_count_fallback(auth_client, db, normal_user):
    library, _, volume = _create_graph(
        db,
        lib_name="reader-default-lib",
        series_name="Countdown",
    )

    c1 = _add_comic(db, volume, number="1", title="Countdown One", page_count=0)
    c2 = _add_comic(db, volume, number="2", title="Countdown Two", page_count=0)
    c3 = _add_comic(db, volume, number="3", title="Countdown Three", page_count=0)

    normal_user.accessible_libraries.append(library)
    db.commit()

    with patch("app.api.reader.ImageService.get_page_count", return_value=77):
        response = auth_client.get(f"/api/reader/{c2.id}/read-init")

    assert response.status_code == 200
    payload = response.json()
    assert payload["comic_id"] == c2.id
    assert payload["prev_comic_id"] == c3.id
    assert payload["next_comic_id"] == c1.id
    assert payload["page_count"] == 77
    assert payload["page_cache_key"] == f"{int(c2.updated_at.timestamp())}-{ARCHIVE_PAGE_ORDER_VERSION}"
    assert payload["context_type"] == "volume"
    assert payload["context_total"] == 3
    assert payload["context_position"] == 2
    assert payload["context_label"] == "Countdown (vol 1)"


def test_reader_init_zero_hour_uses_reverse_issue_numbers_before_dates(auth_client, db, normal_user):
    library, series, volume = _create_graph(
        db,
        lib_name="reader-zero-hour-lib",
        series_name="Zero Hour: Crisis in Time",
    )

    issues_by_number = {
        number: _add_comic(
            db,
            volume,
            number=str(number),
            title=f"Zero Hour #{number}",
            year=1994,
            month=5 + number,
            day=1,
            page_count=12,
        )
        for number in range(0, 5)
    }

    normal_user.accessible_libraries.append(library)
    db.commit()

    default_response = auth_client.get(f"/api/reader/{issues_by_number[2].id}/read-init")
    assert default_response.status_code == 200
    default_payload = default_response.json()
    assert default_payload["prev_comic_id"] == issues_by_number[3].id
    assert default_payload["next_comic_id"] == issues_by_number[1].id
    assert default_payload["context_position"] == 3

    series_response = auth_client.get(
        f"/api/reader/{issues_by_number[2].id}/read-init?context_type=series&context_id={series.id}"
    )
    assert series_response.status_code == 200
    series_payload = series_response.json()
    assert series_payload["prev_comic_id"] == issues_by_number[3].id
    assert series_payload["next_comic_id"] == issues_by_number[1].id
    assert series_payload["context_position"] == 3


def test_reader_init_prefers_issue_number_before_release_dates(auth_client, db, normal_user):
    library, series, volume = _create_graph(
        db,
        lib_name="reader-release-date-lib",
        series_name="Hawk & Dove",
        volume_number=2,
    )

    issues = [
        _add_comic(
            db,
            volume,
            number=str(number),
            title=f"Hawk & Dove #{number}",
            year=1988,
            month={1: 7, 2: 8, 3: 9, 4: 5, 5: 6}[number],
            day=1,
            page_count=12,
        )
        for number in range(1, 6)
    ]

    normal_user.accessible_libraries.append(library)
    db.commit()

    default_response = auth_client.get(f"/api/reader/{issues[0].id}/read-init")
    assert default_response.status_code == 200
    default_payload = default_response.json()
    assert default_payload["prev_comic_id"] is None
    assert default_payload["next_comic_id"] == issues[1].id
    assert default_payload["context_position"] == 1

    series_response = auth_client.get(
        f"/api/reader/{issues[0].id}/read-init?context_type=series&context_id={series.id}"
    )
    assert series_response.status_code == 200
    series_payload = series_response.json()
    assert series_payload["prev_comic_id"] is None
    assert series_payload["next_comic_id"] == issues[1].id
    assert series_payload["context_position"] == 1


def test_reader_init_access_and_age_restriction_guards(auth_client, db, normal_user):
    library, _, volume = _create_graph(
        db,
        lib_name="reader-guard-lib",
        series_name="Reader Guard",
    )
    comic = _add_comic(
        db,
        volume,
        number="1",
        title="Guarded Comic",
        age_rating="Mature 17+",
        page_count=12,
    )
    db.commit()

    no_access = auth_client.get(f"/api/reader/{comic.id}/read-init")
    assert no_access.status_code == 404
    assert no_access.json() == {"detail": "Comic not found"}

    normal_user.accessible_libraries.append(library)
    normal_user.max_age_rating = "Teen"
    normal_user.allow_unknown_age_ratings = False
    db.commit()

    restricted = auth_client.get(f"/api/reader/{comic.id}/read-init")
    assert restricted.status_code == 403
    assert restricted.json() == {"detail": "Content restricted by age rating"}


def test_reader_init_pull_list_context_and_value_error_fallback(auth_client, db, normal_user):
    library, _, volume = _create_graph(
        db,
        lib_name="reader-pull-lib",
        series_name="Reader Pull",
    )

    safe = _add_comic(db, volume, number="1", title="Pull Safe", age_rating="Teen", page_count=20)
    banned = _add_comic(db, volume, number="2", title="Pull Banned", age_rating="Mature 17+", page_count=20)

    list_with_safe = PullList(user_id=normal_user.id, name="Pull With Safe")
    list_without_safe = PullList(user_id=normal_user.id, name="Pull Without Safe")
    db.add_all([list_with_safe, list_without_safe])
    db.flush()

    db.add_all([
        PullListItem(pull_list_id=list_with_safe.id, comic_id=banned.id, sort_order=1),
        PullListItem(pull_list_id=list_with_safe.id, comic_id=safe.id, sort_order=2),
        PullListItem(pull_list_id=list_without_safe.id, comic_id=banned.id, sort_order=1),
    ])

    normal_user.accessible_libraries.append(library)
    normal_user.max_age_rating = "Teen"
    normal_user.allow_unknown_age_ratings = False
    db.commit()

    scoped = auth_client.get(
        f"/api/reader/{safe.id}/read-init?context_type=pull_list&context_id={list_with_safe.id}"
    )
    assert scoped.status_code == 200
    scoped_payload = scoped.json()
    assert scoped_payload["context_label"] == "Pull With Safe"
    assert scoped_payload["context_total"] == 1
    assert scoped_payload["context_position"] == 1
    assert scoped_payload["prev_comic_id"] is None
    assert scoped_payload["next_comic_id"] is None

    missing_membership = auth_client.get(
        f"/api/reader/{safe.id}/read-init?context_type=pull_list&context_id={list_without_safe.id}"
    )
    assert missing_membership.status_code == 200
    fallback_payload = missing_membership.json()
    assert fallback_payload["context_label"] == ""
    assert fallback_payload["context_total"] == 0
    assert fallback_payload["context_position"] == 0
    assert fallback_payload["prev_comic_id"] is None
    assert fallback_payload["next_comic_id"] is None


def _assert_no_context(payload):
    assert payload["context_label"] == ""
    assert payload["context_total"] == 0
    assert payload["context_position"] == 0
    assert payload["prev_comic_id"] is None
    assert payload["next_comic_id"] is None


def test_reader_init_ignores_another_users_pull_list(auth_client, db, normal_user):
    library, _, volume = _create_graph(db, lib_name="reader-other-pull-lib", series_name="Reader Other Pull")
    first = _add_comic(db, volume, number="1", title="Other Pull One", page_count=20)
    second = _add_comic(db, volume, number="2", title="Other Pull Two", page_count=20)
    other_user = User(
        username="otherreader",
        email="otherreader@example.com",
        hashed_password=get_password_hash("password123"),
        is_superuser=False,
        is_active=True,
    )
    db.add(other_user)
    db.flush()
    their_list = PullList(user_id=other_user.id, name="Someone Else's Stack")
    db.add(their_list)
    db.flush()
    db.add_all([
        PullListItem(pull_list_id=their_list.id, comic_id=first.id, sort_order=0),
        PullListItem(pull_list_id=their_list.id, comic_id=second.id, sort_order=1),
    ])
    normal_user.accessible_libraries.append(library)
    db.commit()

    response = auth_client.get(
        f"/api/reader/{first.id}/read-init?context_type=pull_list&context_id={their_list.id}"
    )

    assert response.status_code == 200
    _assert_no_context(response.json())


def test_reader_init_opens_comic_that_is_not_in_the_context(auth_client, db, normal_user):
    """A comic removed from a list still opens from an old link, without naming the context."""
    library, _, volume = _create_graph(db, lib_name="reader-stale-lib", series_name="Reader Stale")
    hidden_library, hidden_series, hidden_volume = _create_graph(
        db, lib_name="reader-stale-hidden-lib", series_name="Reader Stale Hidden",
    )
    comic = _add_comic(db, volume, number="1", title="Stale One", page_count=20)
    listed = _add_comic(db, volume, number="2", title="Stale Two", page_count=20)
    _add_comic(db, hidden_volume, number="1", title="Stale Hidden", page_count=20)
    pull_list = PullList(user_id=normal_user.id, name="Stale Stack")
    reading_list = ReadingList(name="Stale Reading List", description="")
    collection = Collection(name="Stale Collection", description="")
    db.add_all([pull_list, reading_list, collection])
    db.flush()
    db.add_all([
        PullListItem(pull_list_id=pull_list.id, comic_id=listed.id, sort_order=0),
        ReadingListItem(reading_list_id=reading_list.id, comic_id=listed.id, position=1),
        CollectionItem(collection_id=collection.id, comic_id=listed.id),
    ])
    normal_user.accessible_libraries.append(library)
    db.commit()

    for context_type, context_id in (
        ("pull_list", pull_list.id),
        ("reading_list", reading_list.id),
        ("collection", collection.id),
        ("series", hidden_series.id),
    ):
        response = auth_client.get(
            f"/api/reader/{comic.id}/read-init?context_type={context_type}&context_id={context_id}"
        )
        assert response.status_code == 200, context_type
        _assert_no_context(response.json())


def test_reader_init_does_not_name_an_age_restricted_series(auth_client, db, normal_user):
    library, _, volume = _create_graph(db, lib_name="reader-banned-name-lib", series_name="Reader Allowed")
    banned_series = Series(name="Reader Banned Name", library=library)
    banned_volume = Volume(series=banned_series, volume_number=1)
    db.add_all([banned_series, banned_volume])
    db.flush()
    comic = _add_comic(db, volume, number="1", title="Allowed One", age_rating="Teen", page_count=20)
    _add_comic(db, banned_volume, number="1", title="Banned One", age_rating="Mature 17+", page_count=20)
    normal_user.accessible_libraries.append(library)
    normal_user.max_age_rating = "Teen"
    normal_user.allow_unknown_age_ratings = False
    db.commit()

    response = auth_client.get(
        f"/api/reader/{comic.id}/read-init?context_type=series&context_id={banned_series.id}"
    )

    assert response.status_code == 200
    _assert_no_context(response.json())


def test_reader_init_does_not_name_lists_blocked_by_age_rating(auth_client, db, normal_user):
    """A list holding any restricted comic can't be opened, so the reader doesn't use it either."""
    library, _, volume = _create_graph(db, lib_name="reader-blocked-list-lib", series_name="Reader List Allowed")
    banned_series = Series(name="Reader List Banned", library=library)
    banned_volume = Volume(series=banned_series, volume_number=1)
    db.add_all([banned_series, banned_volume])
    db.flush()
    comic = _add_comic(db, volume, number="1", title="Allowed One", age_rating="Teen", page_count=20)
    sibling = _add_comic(db, volume, number="2", title="Allowed Two", age_rating="Teen", page_count=20)
    banned = _add_comic(db, banned_volume, number="1", title="Banned One", age_rating="Mature 17+", page_count=20)

    lists = {}
    for name, comics in (("Blocked", (comic, sibling, banned)), ("Open", (comic, sibling))):
        reading_list = ReadingList(name=f"{name} Reading List", description="")
        collection = Collection(name=f"{name} Collection", description="")
        db.add_all([reading_list, collection])
        db.flush()
        for position, item in enumerate(comics):
            db.add_all([
                ReadingListItem(reading_list_id=reading_list.id, comic_id=item.id, position=position),
                CollectionItem(collection_id=collection.id, comic_id=item.id),
            ])
        lists[name] = (("reading_list", reading_list), ("collection", collection))

    normal_user.accessible_libraries.append(library)
    normal_user.max_age_rating = "Teen"
    normal_user.allow_unknown_age_ratings = False
    db.commit()

    for context_type, container in lists["Blocked"]:
        response = auth_client.get(
            f"/api/reader/{comic.id}/read-init?context_type={context_type}&context_id={container.id}"
        )
        assert response.status_code == 200, context_type
        _assert_no_context(response.json())

    for context_type, container in lists["Open"]:
        payload = auth_client.get(
            f"/api/reader/{comic.id}/read-init?context_type={context_type}&context_id={container.id}"
        ).json()
        assert payload["context_label"] == container.name
        assert payload["context_total"] == 2


def test_reader_init_contexts_skip_comics_in_inaccessible_libraries(auth_client, db, normal_user):
    library, _, volume = _create_graph(db, lib_name="reader-mixed-lib", series_name="Reader Mixed")
    _, _, hidden_volume = _create_graph(db, lib_name="reader-mixed-hidden-lib", series_name="Reader Mixed Hidden")
    first = _add_comic(db, volume, number="1", title="Mixed One", year=2020, page_count=20)
    hidden = _add_comic(db, hidden_volume, number="1", title="Mixed Hidden", year=2021, page_count=20)
    last = _add_comic(db, volume, number="2", title="Mixed Two", year=2022, page_count=20)
    pull_list = PullList(user_id=normal_user.id, name="Mixed Stack")
    reading_list = ReadingList(name="Mixed Reading List", description="")
    collection = Collection(name="Mixed Collection", description="")
    db.add_all([pull_list, reading_list, collection])
    db.flush()
    for index, comic in enumerate((first, hidden, last)):
        db.add_all([
            PullListItem(pull_list_id=pull_list.id, comic_id=comic.id, sort_order=index),
            ReadingListItem(reading_list_id=reading_list.id, comic_id=comic.id, position=index),
            CollectionItem(collection_id=collection.id, comic_id=comic.id),
        ])
    normal_user.accessible_libraries.append(library)
    db.commit()

    for context_type, context_id, label in (
        ("pull_list", pull_list.id, "Mixed Stack"),
        ("reading_list", reading_list.id, "Mixed Reading List"),
        ("collection", collection.id, "Mixed Collection"),
    ):
        payload = auth_client.get(
            f"/api/reader/{first.id}/read-init?context_type={context_type}&context_id={context_id}"
        ).json()
        assert payload["context_label"] == label
        assert payload["context_total"] == 2
        assert payload["next_comic_id"] == last.id


def test_reader_init_reading_list_collection_and_series_contexts(auth_client, db, normal_user):
    library, alpha_series, alpha_volume = _create_graph(
        db,
        lib_name="reader-context-lib",
        series_name="Alpha Line",
        volume_number=1,
    )

    alpha1 = _add_comic(db, alpha_volume, number="1", title="Alpha One", year=2001, page_count=12)
    alpha2 = _add_comic(db, alpha_volume, number="2", title="Alpha Two", year=2001, page_count=12)

    _, reverse_series, reverse_volume = _create_graph(
        db,
        lib_name="reader-context-lib-2",
        series_name="Countdown",
        volume_number=1,
    )
    # Keep reverse series in same accessible library by reassigning.
    reverse_series.library_id = library.id
    db.flush()

    rev1 = _add_comic(db, reverse_volume, number="1", title="Rev One", year=2010, page_count=12)
    rev2 = _add_comic(db, reverse_volume, number="2", title="Rev Two", year=2010, page_count=12)
    rev3 = _add_comic(db, reverse_volume, number="3", title="Rev Three", year=2010, page_count=12)

    reading_list = ReadingList(name="Reader List", description="")
    collection = Collection(name="Reader Collection", description="")
    db.add_all([reading_list, collection])
    db.flush()

    db.add_all([
        ReadingListItem(reading_list_id=reading_list.id, comic_id=alpha1.id, position=1),
        ReadingListItem(reading_list_id=reading_list.id, comic_id=alpha2.id, position=2),
        CollectionItem(collection_id=collection.id, comic_id=rev2.id),
        CollectionItem(collection_id=collection.id, comic_id=alpha1.id),
    ])

    normal_user.accessible_libraries.append(library)
    db.commit()

    rl_resp = auth_client.get(
        f"/api/reader/{alpha2.id}/read-init?context_type=reading_list&context_id={reading_list.id}"
    )
    assert rl_resp.status_code == 200
    rl = rl_resp.json()
    assert rl["context_label"] == "Reader List"
    assert rl["prev_comic_id"] == alpha1.id
    assert rl["next_comic_id"] is None
    assert rl["context_total"] == 2
    assert rl["context_position"] == 2

    coll_resp = auth_client.get(
        f"/api/reader/{rev2.id}/read-init?context_type=collection&context_id={collection.id}"
    )
    assert coll_resp.status_code == 200
    coll = coll_resp.json()
    assert coll["context_label"] == "Reader Collection"
    assert coll["prev_comic_id"] == alpha1.id
    assert coll["next_comic_id"] is None

    series_resp = auth_client.get(
        f"/api/reader/{rev2.id}/read-init?context_type=series&context_id={reverse_series.id}"
    )
    assert series_resp.status_code == 200
    series_payload = series_resp.json()
    assert series_payload["context_label"] == "Countdown"
    assert series_payload["prev_comic_id"] == rev3.id
    assert series_payload["next_comic_id"] == rev1.id


def test_reader_init_story_arc_context_skips_non_member_issues(auth_client, db, normal_user):
    library, series, volume = _create_graph(
        db,
        lib_name="reader-story-arc-lib",
        series_name="Story Arc Series",
    )

    arc_start = _add_comic(db, volume, number="104", title="Arc Start", story_arc="Gap Arc", page_count=12)
    arc_middle = _add_comic(db, volume, number="105", title="Arc Middle", story_arc="Gap Arc", page_count=12)
    _add_comic(db, volume, number="107", title="Filler Story", page_count=12)
    arc_end = _add_comic(db, volume, number="108", title="Arc End", story_arc="Gap Arc", page_count=12)

    normal_user.accessible_libraries.append(library)
    db.commit()

    response = auth_client.get(
        f"/api/reader/{arc_middle.id}/read-init"
        f"?context_type=story_arc"
        f"&story_arc=Gap%20Arc"
        f"&context_scope=series"
        f"&context_scope_id={series.id}"
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["context_type"] == "story_arc"
    assert payload["context_label"] == "Gap Arc"
    assert payload["context_total"] == 3
    assert payload["context_position"] == 2
    assert payload["prev_comic_id"] == arc_start.id
    assert payload["next_comic_id"] == arc_end.id


def test_reader_init_story_arc_context_respects_volume_scope(auth_client, db, normal_user):
    library, _, first_volume = _create_graph(
        db,
        lib_name="reader-story-arc-scope-lib",
        series_name="Story Arc Scope",
    )
    second_volume = Volume(series=first_volume.series, volume_number=2)
    db.add(second_volume)
    db.flush()

    first = _add_comic(db, first_volume, number="1", title="Scoped Arc One", story_arc="Shared Arc", page_count=12)
    second = _add_comic(db, first_volume, number="2", title="Scoped Arc Two", story_arc="Shared Arc", page_count=12)
    _add_comic(db, second_volume, number="3", title="Other Volume Arc", story_arc="Shared Arc", page_count=12)

    normal_user.accessible_libraries.append(library)
    db.commit()

    response = auth_client.get(
        f"/api/reader/{first.id}/read-init"
        f"?context_type=story_arc"
        f"&story_arc=Shared%20Arc"
        f"&context_scope=volume"
        f"&context_scope_id={first_volume.id}"
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["context_total"] == 2
    assert payload["context_position"] == 1
    assert payload["prev_comic_id"] is None
    assert payload["next_comic_id"] == second.id


def test_reader_page_endpoint_requires_authentication(client, db):
    _, _, volume = _create_graph(db, lib_name="reader-page-lib", series_name="Reader Pages")
    comic = _add_comic(db, volume, number="1", title="Page Comic")
    db.commit()

    response = client.get(f"/api/reader/{comic.id}/page/1")

    assert response.status_code == 401
    assert response.json() == {"detail": "Not authenticated"}


def test_reader_page_endpoint_hides_inaccessible_library_comics(auth_client, db):
    _, _, volume = _create_graph(db, lib_name="reader-page-hidden-lib", series_name="Hidden Reader Pages")
    comic = _add_comic(db, volume, number="1", title="Hidden Page Comic")
    db.commit()

    with patch("app.api.reader.ImageService.get_page_image") as mock_page:
        response = auth_client.get(f"/api/reader/{comic.id}/page/1")

    assert response.status_code == 404
    assert response.json() == {"detail": "Comic not found"}
    mock_page.assert_not_called()


def test_reader_page_endpoint_headers_and_errors(auth_client, db, normal_user):
    library, _, volume = _create_graph(db, lib_name="reader-page-lib", series_name="Reader Pages")
    comic = _add_comic(db, volume, number="1", title="Page Comic")
    normal_user.accessible_libraries.append(library)
    db.commit()

    missing = auth_client.get("/api/reader/999999/page/1")
    assert missing.status_code == 404
    assert missing.json() == {"detail": "Comic not found"}

    with patch("app.api.reader.ImageService.get_page_image", return_value=(b"jpeg-bytes", True, "image/jpeg")) as mock_page:
        jpeg = auth_client.get(f"/api/reader/{comic.id}/page/1?sharpen=true&grayscale=true")

    assert jpeg.status_code == 200
    assert jpeg.headers["content-disposition"] == 'inline; filename="page_1.jpg"'
    assert jpeg.headers["cache-control"] == "public, max-age=31536000"
    mock_page.assert_called_once_with(
        str(comic.absolute_path),
        1,
        sharpen=True,
        grayscale=True,
        transcode_webp=False,
    )

    with patch("app.api.reader.ImageService.get_page_image", return_value=(b"png-bytes", False, "image/png")):
        png = auth_client.get(f"/api/reader/{comic.id}/page/2")

    assert png.status_code == 200
    assert png.headers["content-disposition"] == 'inline; filename="page_2.png"'
    assert png.headers["cache-control"] == "no-cache, no-store, must-revalidate"

    with patch("app.api.reader.ImageService.get_page_image", return_value=(b"gif-bytes", False, "image/gif")):
        gif = auth_client.get(f"/api/reader/{comic.id}/page/3")

    assert gif.status_code == 200
    assert gif.headers["content-disposition"] == 'inline; filename="page_3.gif"'

    with patch("app.api.reader.ImageService.get_page_image", return_value=(b"webp-bytes", True, "image/webp")):
        webp = auth_client.get(f"/api/reader/{comic.id}/page/4?webp=true")

    assert webp.status_code == 200
    assert webp.headers["content-disposition"] == 'inline; filename="page_4.webp"'
    assert webp.headers["content-type"].startswith("image/webp")

    with patch("app.api.reader.ImageService.get_page_image", return_value=(b"jxl-bytes", True, "image/jxl")):
        jxl = auth_client.get(f"/api/reader/{comic.id}/page/6")

    assert jxl.status_code == 200
    assert jxl.headers["content-disposition"] == 'inline; filename="page_6.jxl"'
    assert jxl.headers["content-type"].startswith("image/jxl")

    with patch("app.api.reader.ImageService.get_page_image", return_value=(b"avif-bytes", True, "image/avif")):
        avif = auth_client.get(f"/api/reader/{comic.id}/page/7")

    assert avif.status_code == 200
    assert avif.headers["content-disposition"] == 'inline; filename="page_7.avif"'
    assert avif.headers["content-type"].startswith("image/avif")

    with patch("app.api.reader.ImageService.get_page_image", return_value=(None, False, "image/jpeg")):
        no_page = auth_client.get(f"/api/reader/{comic.id}/page/5")

    assert no_page.status_code == 404
    assert no_page.json() == {"detail": "Page not found"}


def test_reader_page_endpoint_serves_zero_fc_cover_as_first_page(auth_client, db, normal_user, tmp_path):
    library, _, volume = _create_graph(db, lib_name="reader-zero-fc-lib", series_name="Reader Zero FC")
    archive_path = tmp_path / "hawk-and-dove.cbz"
    cover_bytes = b"cover-page-bytes"
    first_story_bytes = b"first-story-page-bytes"

    with zipfile.ZipFile(archive_path, "w") as archive:
        archive.writestr("hawk_&_dove.v02_a01.imbie.01.jpg", first_story_bytes)
        archive.writestr("hawk_&_dove.v02_a01.imbie.00fc.jpg", cover_bytes)

    comic = _add_comic(
        db,
        volume,
        number="1",
        title="Zero FC Archive Comic",
        file_path=str(archive_path),
    )
    normal_user.accessible_libraries.append(library)
    db.commit()

    cover_response = auth_client.get(f"/api/reader/{comic.id}/page/0")
    story_response = auth_client.get(f"/api/reader/{comic.id}/page/1")

    assert cover_response.status_code == 200
    assert cover_response.content == cover_bytes
    assert cover_response.headers["content-type"].startswith("image/jpeg")
    assert story_response.status_code == 200
    assert story_response.content == first_story_bytes


def test_reader_page_endpoint_serves_real_jxl_archive_page(auth_client, db, normal_user, tmp_path):
    library, _, volume = _create_graph(db, lib_name="reader-jxl-lib", series_name="Reader JXL")
    archive_path = _build_jxl_cbz(tmp_path)
    comic = _add_comic(
        db,
        volume,
        number="1",
        title="JXL Archive Comic",
        file_path=str(archive_path),
    )
    normal_user.accessible_libraries.append(library)
    db.commit()

    response = auth_client.get(f"/api/reader/{comic.id}/page/0")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("image/jxl")
    assert response.headers["content-disposition"] == 'inline; filename="page_0.jxl"'
    assert len(response.content) > 0


def test_reader_page_endpoint_serves_real_avif_archive_page(auth_client, db, normal_user, tmp_path):
    library, _, volume = _create_graph(db, lib_name="reader-avif-lib", series_name="Reader AVIF")
    archive_path = _build_avif_cbz(tmp_path)
    comic = _add_comic(
        db,
        volume,
        number="1",
        title="AVIF Archive Comic",
        file_path=str(archive_path),
    )
    normal_user.accessible_libraries.append(library)
    db.commit()

    response = auth_client.get(f"/api/reader/{comic.id}/page/0")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("image/avif")
    assert response.headers["content-disposition"] == 'inline; filename="page_0.avif"'
    assert len(response.content) > 0
