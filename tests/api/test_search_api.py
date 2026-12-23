import inspect

import pytest
from sqlalchemy import text

from app.api.search import _get_allowed_library_ids, quick_search
from app.models.collection import Collection, CollectionItem
from app.models.comic import Volume
from app.models.credits import ComicCredit, Person
from app.models.pull_list import PullList, PullListItem
from app.models.reading_list import ReadingList, ReadingListItem
from app.models.series import Series
from app.models.tags import Character, Genre, Location, Team
from app.models.user import User
from tests.factories import create_comic, create_library_with_root, create_search_index


@pytest.fixture
def search_index(db):
    create_search_index(db.connection())
    db.commit()
    yield
    db.execute(text("DROP TABLE comics_fts"))
    db.commit()


def _seed_search_fixture(db, normal_user):
    visible_lib = create_library_with_root(db, "FindMe Visible Library", "/tmp/findme-visible")
    hidden_lib = create_library_with_root(db, "FindMe Hidden Library", "/tmp/findme-hidden")
    visible_root = visible_lib.active_root
    hidden_root = hidden_lib.active_root

    safe_series = Series(name="FindMe Safe Series", library_id=visible_lib.id)
    poisoned_series = Series(name="FindMe Banned Series", library_id=visible_lib.id)
    hidden_series = Series(name="FindMe Hidden Series", library_id=hidden_lib.id)
    db.add_all([safe_series, poisoned_series, hidden_series])
    db.flush()

    safe_vol = Volume(series_id=safe_series.id, volume_number=1)
    poisoned_vol = Volume(series_id=poisoned_series.id, volume_number=1)
    hidden_vol = Volume(series_id=hidden_series.id, volume_number=1)
    db.add_all([safe_vol, poisoned_vol, hidden_vol])
    db.flush()

    safe1 = create_comic(
        db, safe_vol, visible_root, "findme-safe-1.cbz",
        number="1",
        title="FindMe Safe #1",
        year=1984,
        publisher="FindMe Publisher",
        format="mini-series",
        imprint="FindMe Imprint",
        age_rating="Teen",
        language_iso="en",
        filename="findme-safe-1.cbz",
    )
    safe2 = create_comic(
        db, safe_vol, visible_root, "findme-safe-2.cbz",
        number="2",
        title="FindMe Safe #2",
        year=1985,
        publisher="FindMe Publisher",
        format="mini-series",
        imprint="FindMe Imprint",
        age_rating="Teen",
        language_iso="en",
        filename="findme-safe-2.cbz",
    )
    banned = create_comic(
        db, poisoned_vol, visible_root, "findme-banned.cbz",
        number="1",
        title="FindMe Banned",
        publisher="FindMe Banned Publisher",
        format="annual",
        imprint="FindMe Bad Imprint",
        age_rating="Mature 17+",
        language_iso="jp",
        filename="findme-banned.cbz",
    )
    hidden = create_comic(
        db, hidden_vol, hidden_root, "findme-hidden.cbz",
        number="1",
        title="FindMe Hidden",
        publisher="FindMe Hidden Publisher",
        format="one-shot",
        imprint="FindMe Hidden Imprint",
        age_rating="Teen",
        language_iso="fr",
        filename="findme-hidden.cbz",
    )

    safe_character = Character(name="FindMe Hero")
    banned_character = Character(name="FindMe Villain")
    safe_team = Team(name="FindMe Team")
    banned_team = Team(name="FindMe Evil Team")
    safe_location = Location(name="FindMe City")
    banned_location = Location(name="FindMe Forbidden City")
    safe_genre = Genre(name="FindMe Adventure")
    banned_genre = Genre(name="FindMe Mature Genre")
    hidden_genre = Genre(name="FindMe Hidden Genre")
    db.add_all([
        safe_character,
        banned_character,
        safe_team,
        banned_team,
        safe_location,
        banned_location,
        safe_genre,
        banned_genre,
        hidden_genre,
    ])
    db.flush()

    safe1.characters.append(safe_character)
    safe2.characters.append(safe_character)
    banned.characters.append(banned_character)

    safe1.teams.append(safe_team)
    safe2.teams.append(safe_team)
    banned.teams.append(banned_team)

    safe1.locations.append(safe_location)
    safe2.locations.append(safe_location)
    banned.locations.append(banned_location)

    safe1.genres.append(safe_genre)
    safe2.genres.append(safe_genre)
    banned.genres.append(banned_genre)
    hidden.genres.append(hidden_genre)

    safe_writer = Person(name="FindMe Writer")
    banned_writer = Person(name="FindMe Banned Writer")
    db.add_all([safe_writer, banned_writer])
    db.flush()

    db.add_all([
        ComicCredit(comic_id=safe1.id, person_id=safe_writer.id, role="writer"),
        ComicCredit(comic_id=safe2.id, person_id=safe_writer.id, role="writer"),
        ComicCredit(comic_id=banned.id, person_id=banned_writer.id, role="writer"),
    ])

    safe_collection = Collection(name="FindMe Safe Collection", description="safe")
    banned_collection = Collection(name="FindMe Banned Collection", description="banned")
    hidden_collection = Collection(name="FindMe Hidden Collection", description="hidden")
    db.add_all([safe_collection, banned_collection, hidden_collection])
    db.flush()

    db.add_all([
        CollectionItem(collection_id=safe_collection.id, comic_id=safe1.id),
        CollectionItem(collection_id=banned_collection.id, comic_id=banned.id),
        CollectionItem(collection_id=hidden_collection.id, comic_id=hidden.id),
    ])

    safe_reading_list = ReadingList(name="FindMe Safe Reading List", description="safe")
    banned_reading_list = ReadingList(name="FindMe Banned Reading List", description="banned")
    hidden_reading_list = ReadingList(name="FindMe Hidden Reading List", description="hidden")
    db.add_all([safe_reading_list, banned_reading_list, hidden_reading_list])
    db.flush()

    db.add_all([
        ReadingListItem(reading_list_id=safe_reading_list.id, comic_id=safe1.id, position=1),
        ReadingListItem(reading_list_id=banned_reading_list.id, comic_id=banned.id, position=1),
        ReadingListItem(reading_list_id=hidden_reading_list.id, comic_id=hidden.id, position=1),
    ])

    other_user = User(
        username="findme-other-user",
        email="findme-other@example.com",
        hashed_password="x",
        is_superuser=False,
        is_active=True,
    )
    db.add(other_user)
    db.flush()

    safe_pull = PullList(user_id=normal_user.id, name="FindMe Safe Pull", description="safe")
    banned_pull = PullList(user_id=normal_user.id, name="FindMe Banned Pull", description="banned")
    other_pull = PullList(user_id=other_user.id, name="FindMe Other Pull", description="other")
    db.add_all([safe_pull, banned_pull, other_pull])
    db.flush()

    db.add_all([
        PullListItem(pull_list_id=safe_pull.id, comic_id=safe1.id, sort_order=1),
        PullListItem(pull_list_id=banned_pull.id, comic_id=banned.id, sort_order=1),
        PullListItem(pull_list_id=other_pull.id, comic_id=safe1.id, sort_order=1),
    ])

    normal_user.accessible_libraries.append(visible_lib)
    normal_user.max_age_rating = "Teen"
    normal_user.allow_unknown_age_ratings = False

    db.commit()

    return {
        "visible_lib": visible_lib,
        "safe_series": safe_series,
        "poisoned_series": poisoned_series,
        "hidden_series": hidden_series,
    }


def test_get_allowed_library_ids_helper(db, normal_user, admin_user):
    lib = create_library_with_root(db, "search-helper-lib", "/tmp/search-helper")

    normal_user.accessible_libraries.append(lib)
    db.commit()

    assert _get_allowed_library_ids(admin_user) is None
    assert _get_allowed_library_ids(normal_user) == [lib.id]


def test_search_suggestions_respects_rls_age_and_field_routes(auth_client, db, normal_user):
    _seed_search_fixture(db, normal_user)

    def suggest(field, value):
        response = auth_client.get(f"/api/search/suggestions?field={field}&query={value}")
        assert response.status_code == 200
        return response.json()

    series = suggest("series", "FindMe")
    assert "FindMe Safe Series" in series
    assert "FindMe Banned Series" not in series
    assert "FindMe Hidden Series" not in series

    assert suggest("library", "FindMe") == ["FindMe Visible Library"]
    assert suggest("publisher", "Publisher") == ["FindMe Publisher"]
    assert suggest("character", "FindMe") == ["FindMe Hero"]
    assert suggest("team", "FindMe") == ["FindMe Team"]
    assert suggest("writer", "FindMe") == ["FindMe Writer"]
    assert suggest("collection", "FindMe") == ["FindMe Safe Collection"]
    assert suggest("location", "FindMe") == ["FindMe City"]
    assert suggest("genre", "FindMe") == ["FindMe Adventure"]
    assert suggest("format", "mini") == ["mini-series"]
    assert suggest("imprint", "FindMe") == ["FindMe Imprint"]
    assert suggest("age_rating", "Teen") == ["Teen"]
    assert suggest("language", "en") == ["en"]
    assert suggest("reading_list", "FindMe") == ["FindMe Safe Reading List"]
    assert suggest("pull_list", "FindMe") == ["FindMe Safe Pull"]
    assert suggest("not-a-field", "FindMe") == []


def test_search_suggestions_validation(auth_client):
    response = auth_client.get("/api/search/suggestions?field=series&query=")
    assert response.status_code == 422


def test_quick_search_segments_and_scoping(auth_client, db, normal_user):
    _seed_search_fixture(db, normal_user)

    response = auth_client.get("/api/search/quick?q=FindMe")

    assert response.status_code == 200
    payload = response.json()

    assert [row["name"] for row in payload["series"]] == ["FindMe Safe Series"]
    assert payload["series"][0]["year"] == 1984
    assert [row["name"] for row in payload["collections"]] == ["FindMe Safe Collection"]
    assert [row["name"] for row in payload["reading_lists"]] == ["FindMe Safe Reading List"]

    assert [row["name"] for row in payload["people"]] == ["FindMe Writer"]
    assert [row["name"] for row in payload["characters"]] == ["FindMe Hero"]
    assert [row["name"] for row in payload["teams"]] == ["FindMe Team"]
    assert [row["name"] for row in payload["locations"]] == ["FindMe City"]
    assert [row["name"] for row in payload["pull_lists"]] == ["FindMe Safe Pull"]


def test_search_suggestions_and_quick_respect_library_metadata_toggles(auth_client, db, normal_user):
    data = _seed_search_fixture(db, normal_user)
    data["visible_lib"].parse_collections = False
    data["visible_lib"].parse_reading_lists = False
    db.commit()

    collection_suggest = auth_client.get("/api/search/suggestions?field=collection&query=FindMe")
    reading_list_suggest = auth_client.get("/api/search/suggestions?field=reading_list&query=FindMe")
    quick = auth_client.get("/api/search/quick?q=FindMe")

    assert collection_suggest.status_code == 200
    assert reading_list_suggest.status_code == 200
    assert quick.status_code == 200
    assert collection_suggest.json() == []
    assert reading_list_suggest.json() == []
    assert quick.json()["collections"] == []
    assert quick.json()["reading_lists"] == []


def test_quick_search_validation_for_short_query(auth_client):
    response = auth_client.get("/api/search/quick?q=f")
    assert response.status_code == 422


def test_quick_search_superuser_sees_all_series(admin_client, db, normal_user):
    _seed_search_fixture(db, normal_user)

    response = admin_client.get("/api/search/quick?q=FindMe")

    assert response.status_code == 200
    names = {row["name"] for row in response.json()["series"]}
    assert "FindMe Safe Series" in names
    assert "FindMe Banned Series" in names
    assert "FindMe Hidden Series" in names


def _add_series_with_comic(db, names):
    library = create_library_with_root(db, "Quick Search Library", "/tmp/quick-search")
    for name in names:
        series = Series(name=name, library_id=library.id)
        db.add(series)
        db.flush()
        volume = Volume(series_id=series.id, volume_number=1)
        db.add(volume)
        db.flush()
        create_comic(db, volume, library.active_root, f"series-{series.id}.cbz",
                     filename=f"series-{series.id}.cbz", number="1")
    db.commit()


def _quick_series_names(client, q):
    response = client.get("/api/search/quick", params={"q": q})
    assert response.status_code == 200
    return [row["name"] for row in response.json()["series"]]


def test_quick_search_ignores_word_order_and_punctuation(admin_client, db):
    _add_series_with_comic(db, ["100 Bullets: Brother Lono", "Captain America: Sam Wilson", "Captain Marvel"])

    def series_names(q):
        return _quick_series_names(admin_client, q)

    assert series_names("brother lono 100 bullets") == ["100 Bullets: Brother Lono"]
    assert series_names("sam wilson captain america") == ["Captain America: Sam Wilson"]
    assert series_names("captain america: sam wilson") == ["Captain America: Sam Wilson"]
    assert series_names("bullets lono") == ["100 Bullets: Brother Lono"]
    assert series_names("captain lono") == []


def test_quick_search_lists_closest_matches_first(admin_client, db):
    # Loose matches are created first so they would fill the 5-result limit without ranking.
    _add_series_with_comic(db, [
        "Captain Marvel and the America Squad",
        "Captain Britain Visits America",
        "America's Best Captain Stories",
        "Captain Atom: America Rising",
        "Captain Carter in America",
        "Captain Universe Saves America",
        "All-New Captain America",
        "Captain America: Sam Wilson",
        "Captain America",
    ])

    names = _quick_series_names(admin_client, "captain america")

    assert len(names) == 5
    assert names[:3] == ["Captain America", "Captain America: Sam Wilson", "All-New Captain America"]


def test_quick_search_series_include_issue_count_and_cover(auth_client, db, normal_user):
    _seed_search_fixture(db, normal_user)

    series = auth_client.get("/api/search/quick?q=FindMe").json()["series"][0]

    assert series["issue_count"] == 2
    assert series["thumbnail_path"].startswith("/api/comics/")


def test_quick_search_issues_respect_library_access_and_age_rating(auth_client, db, normal_user, search_index):
    _seed_search_fixture(db, normal_user)

    issues = auth_client.get("/api/search/quick?q=FindMe").json()["issues"]

    assert [issue["name"] for issue in issues] == ["FindMe Safe #1", "FindMe Safe #2"]
    assert issues[0]["series_name"] == "FindMe Safe Series"
    assert issues[0]["number"] == "1"
    assert issues[0]["year"] == 1984
    assert issues[0]["thumbnail_path"].startswith(f"/api/comics/{issues[0]['id']}/thumbnail")


def test_quick_search_superuser_sees_all_issues(admin_client, db, normal_user, search_index):
    _seed_search_fixture(db, normal_user)

    issues = admin_client.get("/api/search/quick?q=FindMe").json()["issues"]

    assert {issue["name"] for issue in issues} == {
        "FindMe Safe #1", "FindMe Safe #2", "FindMe Banned", "FindMe Hidden",
    }


def test_quick_search_issues_match_title_with_series_words(admin_client, db, search_index):
    library = create_library_with_root(db, "Issue Search Library", "/tmp/issue-search")
    series = Series(name="Batman", library_id=library.id)
    db.add(series)
    db.flush()
    volume = Volume(series_id=series.id, volume_number=1)
    db.add(volume)
    db.flush()
    for number, title in (("1", "The Killing Joke"), ("2", "Night of the Stalker"), ("3", None)):
        create_comic(db, volume, library.active_root, f"batman-{number}.cbz",
                     filename=f"batman-{number}.cbz", number=number, title=title)
    db.commit()

    def issue_titles(q):
        response = admin_client.get("/api/search/quick", params={"q": q, "group": "issues"})
        assert response.status_code == 200
        return [issue["name"] for issue in response.json()["issues"]]

    assert issue_titles("killing joke") == ["The Killing Joke"]
    assert issue_titles("joke batman") == ["The Killing Joke"]
    assert issue_titles("stalk") == ["Night of the Stalker"]
    # The series name alone belongs to the series result, not to every one of its issues.
    assert issue_titles("batman") == []
    # Full-text query syntax in the search is treated as plain words.
    assert issue_titles('killing" AND (joke*') == []
    assert issue_titles('"killing" (joke*') == ["The Killing Joke"]
    assert issue_titles("--") == []


def test_quick_search_still_answers_without_full_text_index(admin_client, db):
    _add_series_with_comic(db, ["Captain Marvel"])

    payload = admin_client.get("/api/search/quick?q=captain").json()

    assert [row["name"] for row in payload["series"]] == ["Captain Marvel"]
    assert payload["issues"] == []


def test_quick_search_group_and_limit(admin_client, db):
    _add_series_with_comic(db, [f"Captain Number {number}" for number in range(8)])

    assert len(_quick_series_names(admin_client, "captain")) == 5

    response = admin_client.get("/api/search/quick?q=captain&group=series&group=people&limit=25")
    assert response.status_code == 200
    payload = response.json()
    assert set(payload) == {"series", "people"}
    assert len(payload["series"]) == 8

    assert admin_client.get("/api/search/quick?q=captain&group=unknown").status_code == 422
    assert admin_client.get("/api/search/quick?q=captain&limit=26").status_code == 422


def test_quick_search_is_sync_so_it_runs_in_the_threadpool():
    # An async route would run its blocking queries on the event loop and stall the whole worker.
    assert not inspect.iscoroutinefunction(quick_search)
