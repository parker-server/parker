import json
from datetime import datetime, time, timedelta, timezone

from app.models.activity_log import ActivityLog
from app.models.comic import Comic, Volume
from app.models.credits import ComicCredit, Person
from app.models.reading_progress import ReadingProgress
from app.models.series import Series
from app.models.tags import Character, Genre
from app.services.statistics import StatisticsService
from tests.factories import create_library_with_root


def _create_series_volume(db, prefix: str, user=None):
    library = create_library_with_root(db, f"{prefix}-lib", f"/tmp/{prefix}-lib")
    if user is not None:
        user.accessible_libraries.append(library)
    series = Series(name=f"{prefix}-series", library=library)
    volume = Volume(series=series, volume_number=1)
    db.add_all([series, volume])
    db.flush()
    return series, volume


def _create_comic(db, volume: Volume, slug: str, number: str, page_count: int, *, age_rating: str = "Teen"):
    root = volume.series.library.active_root
    comic = Comic(
        volume_id=volume.id,
        number=number,
        title=f"{slug}-title",
        filename=f"{slug}.cbz",
        library_root_id=root.id,
        relative_path=f"{slug}.cbz",
        page_count=page_count,
        publisher="Stat Pub",
        age_rating=age_rating,
    )
    db.add(comic)
    db.flush()
    return comic


def _add_progress(db, user_id: int, comic_id: int, total_pages: int, *, read_at: datetime, created_at: datetime):
    db.add(
        ReadingProgress(
            user_id=user_id,
            comic_id=comic_id,
            current_page=max(total_pages - 1, 0),
            total_pages=total_pages,
            completed=True,
            last_read_at=read_at,
            created_at=created_at,
        )
    )


def _add_activity(db, user_id: int, comic_id: int, pages_read: int, *, at: datetime):
    db.add(
        ActivityLog(
            user_id=user_id,
            comic_id=comic_id,
            pages_read=pages_read,
            start_page=0,
            end_page=pages_read,
            created_at=at,
        )
    )


def _midday(day):
    return datetime.combine(day, time(12, 0), tzinfo=timezone.utc)


def test_year_wrapped_populated_payload(db, normal_user):
    year = 2025

    series_a, volume_a = _create_series_volume(db, "year-a", user=normal_user)
    series_b, volume_b = _create_series_volume(db, "year-b", user=normal_user)

    comic_a1 = _create_comic(db, volume_a, "year-a1", "1", 200)
    comic_a2 = _create_comic(db, volume_a, "year-a2", "2", 200)
    comic_b1 = _create_comic(db, volume_b, "year-b1", "1", 100)

    writer_a = Person(name="Year Writer A")
    writer_b = Person(name="Year Writer B")
    artist_a = Person(name="Year Artist A")
    artist_b = Person(name="Year Artist B")
    genre_a = Genre(name="Year Genre A")
    genre_b = Genre(name="Year Genre B")
    char_a = Character(name="Year Character A")
    char_b = Character(name="Year Character B")
    db.add_all([writer_a, writer_b, artist_a, artist_b, genre_a, genre_b, char_a, char_b])
    db.flush()

    comic_a1.genres.append(genre_a)
    comic_a2.genres.append(genre_a)
    comic_b1.genres.append(genre_b)

    comic_a1.characters.append(char_a)
    comic_a2.characters.append(char_a)
    comic_b1.characters.append(char_b)

    db.add_all(
        [
            ComicCredit(comic_id=comic_a1.id, person_id=writer_a.id, role="writer"),
            ComicCredit(comic_id=comic_a2.id, person_id=writer_a.id, role="writer"),
            ComicCredit(comic_id=comic_b1.id, person_id=writer_b.id, role="writer"),
            ComicCredit(comic_id=comic_a1.id, person_id=artist_a.id, role="penciller"),
            ComicCredit(comic_id=comic_a2.id, person_id=artist_a.id, role="penciller"),
            ComicCredit(comic_id=comic_b1.id, person_id=artist_b.id, role="penciller"),
        ]
    )

    jan_10 = datetime(year, 1, 10, 10, 0, tzinfo=timezone.utc)
    jan_11 = datetime(year, 1, 11, 11, 0, tzinfo=timezone.utc)
    mar_5 = datetime(year, 3, 5, 12, 0, tzinfo=timezone.utc)

    _add_progress(db, normal_user.id, comic_a1.id, 200, read_at=jan_10, created_at=datetime(year, 1, 1, tzinfo=timezone.utc))
    _add_progress(db, normal_user.id, comic_a2.id, 200, read_at=jan_11, created_at=datetime(year, 1, 2, tzinfo=timezone.utc))
    _add_progress(db, normal_user.id, comic_b1.id, 100, read_at=mar_5, created_at=datetime(year, 3, 1, tzinfo=timezone.utc))

    _add_activity(db, normal_user.id, comic_a1.id, 60, at=jan_10)
    _add_activity(db, normal_user.id, comic_a2.id, 40, at=jan_11)
    _add_activity(db, normal_user.id, comic_b1.id, 20, at=mar_5)

    db.commit()

    payload = StatisticsService(db, normal_user).get_year_wrapped(year)

    assert payload["year"] == year
    assert payload["stats"]["comics_completed"] == 3
    assert payload["stats"]["total_pages"] == 500
    assert payload["stats"]["series_explored"] == 2
    assert payload["stats"]["volumes_completed"] == 2

    assert payload["favorites"]["top_writer"] == {"name": "Year Writer A", "comics_read": 2}
    assert payload["favorites"]["top_artist"] == {"name": "Year Artist A", "comics_read": 2}
    assert payload["favorites"]["top_series"] == {"name": series_a.name, "issues_read": 2}
    assert payload["favorites"]["top_genre"] == {"name": "Year Genre A", "count": 2}
    assert payload["favorites"]["top_character"] == {"name": "Year Character A", "appearances": 2}

    assert payload["highlights"]["busiest_month"] == {"name": "January", "comics_read": 2}
    assert payload["highlights"]["longest_streak"] == 2
    assert payload["highlights"]["longest_series_completed"] == {"name": series_a.name, "issues_completed": 2}

    assert "full days" in payload["fun_facts"]["marathon"]
    assert payload["velocity"] == {
        "active_days": 3,
        "total_pages_year": 120,
        "pages_per_active_day": 40.0,
        "avg_burst": 40.0,
    }


def test_year_wrapped_busiest_month_uses_read_date_not_cover_month(db, normal_user):
    year = 2025
    _, volume = _create_series_volume(db, "busy", user=normal_user)
    # Cover months are all different in July, and all the same across the other reads
    reads = [(7, 1), (7, 2), (7, 3), (3, 11), (4, 11)]
    for number, (read_month, cover_month) in enumerate(reads, start=1):
        comic = _create_comic(db, volume, f"busy-{number}", str(number), 20)
        comic.month = cover_month
        read_at = _midday(datetime(year, read_month, number))
        _add_progress(db, normal_user.id, comic.id, 20, read_at=read_at, created_at=read_at)
    db.commit()

    payload = StatisticsService(db, normal_user).get_year_wrapped(year)

    assert payload["highlights"]["busiest_month"] == {"name": "July", "comics_read": 3}


def test_year_wrapped_empty_year_uses_fallbacks_and_age_filter_path(db, normal_user):
    year = 2025
    normal_user.max_age_rating = "Teen"
    normal_user.allow_unknown_age_ratings = False
    db.commit()
    db.refresh(normal_user)

    payload = StatisticsService(db, normal_user).get_year_wrapped(year)

    assert payload["stats"] == {
        "comics_completed": 0,
        "total_pages": 0,
        "series_explored": 0,
        "volumes_completed": 0,
        "reading_hours": 0.0,
        "graphic_novels_equivalent": 0.0,
        "days_equivalent": 0.0,
    }

    assert payload["favorites"]["top_writer"] == {"name": None, "comics_read": 0}
    assert payload["favorites"]["top_artist"] == {"name": None, "comics_read": 0}
    assert payload["favorites"]["top_series"] == {"name": None, "issues_read": 0}
    assert payload["favorites"]["top_genre"] == {"name": None, "count": 0}
    assert payload["favorites"]["top_character"] == {"name": None, "appearances": 0}

    assert payload["highlights"]["busiest_month"] == {"name": None, "comics_read": 0}
    assert payload["highlights"]["longest_streak"] == 0
    assert payload["highlights"]["longest_series_completed"] == {"name": None, "issues_completed": 0}

    assert payload["fun_facts"]["marathon"] == "That's 0.0 hours of reading!"
    assert payload["velocity"] == {
        "active_days": 1,
        "total_pages_year": 0,
        "pages_per_active_day": 0.0,
        "avg_burst": 0,
    }


def test_active_streak_returns_zero_when_no_activity(db, normal_user):
    assert StatisticsService(db, normal_user).get_active_streak() == 0


def test_active_streak_returns_zero_for_stale_activity(db, normal_user):
    _, volume = _create_series_volume(db, "stale", user=normal_user)
    comic = _create_comic(db, volume, "stale-1", "1", 20)

    stale_date = _midday((datetime.now(timezone.utc) - timedelta(days=3)).date())
    _add_activity(db, normal_user.id, comic.id, 10, at=stale_date)
    db.commit()

    assert StatisticsService(db, normal_user).get_active_streak() == 0


def test_active_streak_counts_consecutive_days_until_gap(db, normal_user):
    _, volume = _create_series_volume(db, "streak", user=normal_user)
    comic = _create_comic(db, volume, "streak-1", "1", 20)

    today = datetime.now(timezone.utc).date()
    dates = [today, today - timedelta(days=1), today - timedelta(days=2), today - timedelta(days=4)]

    for idx, day in enumerate(dates):
        _add_activity(db, normal_user.id, comic.id, 5 + idx, at=_midday(day))

    db.commit()

    assert StatisticsService(db, normal_user).get_active_streak() == 3


def _seed_tagged_read(db, user, prefix: str, *, issues: int, read_at: datetime, library_user=None):
    """Create a fully tagged series and mark every issue read, whether or not the user can see it."""
    series, volume = _create_series_volume(db, prefix, user=library_user)
    writer = Person(name=f"{prefix} writer")
    artist = Person(name=f"{prefix} artist")
    genre = Genre(name=f"{prefix} genre")
    character = Character(name=f"{prefix} character")
    db.add_all([writer, artist, genre, character])
    db.flush()

    for number in range(1, issues + 1):
        comic = _create_comic(db, volume, f"{prefix}-{number}", str(number), 20)
        comic.publisher = f"{prefix} publisher"
        comic.genres.append(genre)
        comic.characters.append(character)
        db.add_all([
            ComicCredit(comic_id=comic.id, person_id=writer.id, role="writer"),
            ComicCredit(comic_id=comic.id, person_id=artist.id, role="penciller"),
        ])
        _add_progress(db, user.id, comic.id, 20, read_at=read_at, created_at=read_at)
        _add_activity(db, user.id, comic.id, 20, at=read_at)

    db.commit()
    return series


def test_dashboard_stats_leave_out_inaccessible_libraries(db, normal_user):
    today = datetime.now(timezone.utc).date()
    visible_day = today - timedelta(days=1)
    hidden_day = today - timedelta(days=5)
    _seed_tagged_read(db, normal_user, "visible", issues=1, read_at=_midday(visible_day), library_user=normal_user)
    _seed_tagged_read(db, normal_user, "hidden", issues=3, read_at=_midday(hidden_day))

    payload = StatisticsService(db, normal_user).get_dashboard_payload()

    assert "hidden" not in json.dumps(payload)
    assert payload["stats"]["issues_read"] == 1
    assert payload["stats"]["pages_turned"] == 20
    assert payload["stats"]["series_explored"] == 1
    assert payload["stats"]["series_completed"] == 1
    assert payload["creators"]["top_writers"] == [{"name": "visible writer", "comics_read": 1}]
    assert payload["creators"]["top_artists"] == [{"name": "visible artist", "comics_read": 1}]
    assert payload["publishers"]["top_publishers"] == [{"name": "visible publisher", "comics_read": 1}]
    assert payload["characters"]["top_characters"] == [{"name": "visible character", "appearances": 1}]
    assert payload["genres"]["genres_explored"] == 1
    assert payload["genres"]["top_genres"] == [{"name": "visible genre", "count": 1, "percentage": 100.0}]
    assert payload["reading_behavior"]["last_30_days"] == {"comics_read": 1, "pages_read": 20}
    assert payload["collection"] == {"total_available": 1, "read_percentage": 100.0}
    assert payload["heatmap"] == {visible_day.isoformat(): 20}


def test_year_wrapped_leaves_out_inaccessible_libraries(db, normal_user):
    year = 2025
    _seed_tagged_read(db, normal_user, "visible", issues=1, read_at=_midday(datetime(year, 2, 1)), library_user=normal_user)
    _seed_tagged_read(db, normal_user, "hidden", issues=3, read_at=_midday(datetime(year, 2, 2)))

    payload = StatisticsService(db, normal_user).get_year_wrapped(year)

    assert "hidden" not in json.dumps(payload)
    assert payload["stats"]["comics_completed"] == 1
    assert payload["stats"]["total_pages"] == 20
    assert payload["stats"]["series_explored"] == 1
    assert payload["stats"]["volumes_completed"] == 1
    assert payload["favorites"]["top_writer"] == {"name": "visible writer", "comics_read": 1}
    assert payload["favorites"]["top_artist"] == {"name": "visible artist", "comics_read": 1}
    assert payload["favorites"]["top_series"] == {"name": "visible-series", "issues_read": 1}
    assert payload["favorites"]["top_genre"] == {"name": "visible genre", "count": 1}
    assert payload["favorites"]["top_character"] == {"name": "visible character", "appearances": 1}
    assert payload["highlights"]["busiest_month"] == {"name": "February", "comics_read": 1}
    assert payload["highlights"]["longest_streak"] == 1
    assert payload["highlights"]["longest_series_completed"] == {"name": "visible-series", "issues_completed": 1}
    assert payload["velocity"] == {
        "active_days": 1,
        "total_pages_year": 20,
        "pages_per_active_day": 20.0,
        "avg_burst": 20.0,
    }


def test_active_streak_counts_only_visible_comics(db, normal_user):
    normal_user.max_age_rating = "Teen"
    _, visible_volume = _create_series_volume(db, "visible", user=normal_user)
    _, mature_volume = _create_series_volume(db, "mature", user=normal_user)
    _, hidden_volume = _create_series_volume(db, "hidden")
    visible = _create_comic(db, visible_volume, "visible-1", "1", 20)
    mature = _create_comic(db, mature_volume, "mature-1", "1", 20, age_rating="Mature 17+")
    hidden = _create_comic(db, hidden_volume, "hidden-1", "1", 20)

    today = datetime.now(timezone.utc).date()
    _add_activity(db, normal_user.id, visible.id, 5, at=_midday(today))
    _add_activity(db, normal_user.id, hidden.id, 5, at=_midday(today - timedelta(days=1)))
    _add_activity(db, normal_user.id, mature.id, 5, at=_midday(today - timedelta(days=1)))
    db.commit()

    assert StatisticsService(db, normal_user).get_active_streak() == 1


def test_admin_stats_include_every_library(db, admin_user):
    now = datetime.now(timezone.utc)
    read_at = _midday(now.date())
    _seed_tagged_read(db, admin_user, "first", issues=1, read_at=read_at)
    _seed_tagged_read(db, admin_user, "second", issues=2, read_at=read_at)
    service = StatisticsService(db, admin_user)

    dashboard = service.get_dashboard_payload()
    wrapped = service.get_year_wrapped(read_at.year)

    assert dashboard["stats"]["issues_read"] == 3
    assert dashboard["collection"]["total_available"] == 3
    assert dashboard["active_streak"] == 1
    assert wrapped["stats"]["comics_completed"] == 3
    assert wrapped["velocity"]["total_pages_year"] == 60
