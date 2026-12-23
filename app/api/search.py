import logging
import re
from fastapi import APIRouter, Depends, Query
from typing import List, Annotated, Literal, Optional
from sqlalchemy import and_, case, func, not_, text
from sqlalchemy.exc import DatabaseError
from sqlalchemy.orm import Query as SqlQuery

from app.api.deps import SessionDep, CurrentUser
from app.models.comic import Comic, Volume
from app.models.series import Series
from app.models.library import Library
from app.models.tags import Character, Team, Location, Genre
from app.models.credits import Person, ComicCredit
from app.models.collection import Collection, CollectionItem
from app.models.reading_list import ReadingList, ReadingListItem
from app.models.pull_list import PullList, PullListItem
from app.core.comic_helpers import (filter_series_query_to_user, get_banned_comic_condition,
                                    get_series_age_restriction, get_smart_covers_by_series, get_thumbnail_url)

logger = logging.getLogger(__name__)

router = APIRouter()

QuickSearchGroup = Literal[
    "series", "issues", "collections", "reading_lists", "people",
    "characters", "teams", "locations", "pull_lists",
]

def _get_allowed_library_ids(user) -> Optional[List[int]]:
    """Returns list of allowed IDs, or None if superuser (all allowed)"""
    if user.is_superuser:
        return None
    return [lib.id for lib in user.accessible_libraries]

def _words_match_condition(column, query: str):
    """
    Every word in the query must appear in the column, in any order.
    Punctuation is ignored, so "sam wilson captain america" finds "Captain America: Sam Wilson".
    """
    words = re.findall(r"[^\W_]+", query)
    if not words:
        return column.ilike(f"%{query}%")
    return and_(*[column.ilike(f"%{word}%") for word in words])

def _closest_match_order(column, query: str) -> list:
    """
    Order matches closest first: names starting with the query, then names
    containing the exact phrase, then the rest. Shorter names break ties.
    """
    query = query.strip()
    closeness = case(
        (column.ilike(f"{query}%"), 0),
        (column.ilike(f"%{query}%"), 1),
        else_=2,
    )
    return [closeness, func.length(column), column]

def _apply_security_scopes(query: SqlQuery, model, user: CurrentUser, allowed_ids: List[int]) -> SqlQuery:
    """
    Applies both Library RLS and Age Rating restrictions dynamically. (non admins)
    """

    # Apply metadata visibility toggles for container models (applies to all users)
    if model == Collection:
        query = (
            query.join(CollectionItem)
            .join(Comic)
            .join(Volume)
            .join(Series)
            .join(Library)
            .filter(Library.parse_collections == True)
        )
    elif model == ReadingList:
        query = (
            query.join(ReadingListItem)
            .join(Comic)
            .join(Volume)
            .join(Series)
            .join(Library)
            .filter(Library.parse_reading_lists == True)
        )

    if user.is_superuser:
        return query

    # 1. Apply Library RLS (If needed)
    if allowed_ids is not None:

        # 1. Series (Direct)
        if model == Series:
            query = query.filter(Series.library_id.in_(allowed_ids))

        # 2. Library (Direct)
        elif model == Library:
            query = query.filter(Library.id.in_(allowed_ids))

        # 3. Comic (Direct) -> Volume -> Series
        elif model == Comic:
            query = query.join(Volume).join(Series).filter(Series.library_id.in_(allowed_ids))

        # 4. Tags/People (Many-to-Many via Comic)
        # We join the relationship to Comic, then up to Series
        # Note: This filters to "Entities appearing in at least one visible book"
        elif model in [Character, Team, Location, Genre]:
            query = query.join(model.comics).join(Volume).join(Series).filter(Series.library_id.in_(allowed_ids))

        # Person -> ComicCredit -> Comic -> Volume -> Series
        elif model == Person:
            query = query.join(ComicCredit).join(Comic).join(Volume).join(Series).filter(Series.library_id.in_(allowed_ids))

        # 5. Containers (Collection/ReadingList)
        elif model == Collection:
            query = query.filter(Series.library_id.in_(allowed_ids))

        # Reading List Logic
        # Only show lists where the user can see at least one book.
        elif model == ReadingList:
            query = query.filter(Series.library_id.in_(allowed_ids))

    # 2. Apply Age Restrictions
    if user.max_age_rating:

        # A. Comic Direct Filtering (e.g. searching Publishers, Formats)
        if model == Comic:
            # Switch to Poison Pill.
            # Don't suggest Publishers/Formats that only exist in Banned Series.
            age_filter = get_series_age_restriction(user)
            if age_filter is not None:
                query = query.filter(age_filter)

        # B. Series Poison Pill
        elif model == Series:
            age_filter = get_series_age_restriction(user)
            if age_filter is not None:
                query = query.filter(age_filter)

        # C. Indirect Filtering (Tags/People/Location/Genre/Person joined to Comic)
        # We ensure they only appear if connected to an ALLOWED comic
        elif model in [Character, Team, Location, Genre, Person]:

            # Switch to Poison Pill.
            # Don't suggest Characters/Creators/Other tags that only exist in Banned Series.
            # Since we joined Series above (in RLS block), this filter works automatically.
            age_filter = get_series_age_restriction(user)
            if age_filter is not None:
                query = query.filter(age_filter)

        # D. Containers (Collection/Lists)
        elif model in [Collection, ReadingList, PullList]:

            # Filter out containers with banned content
            # Logic: not_(Container.items.any(Item.comic.has(Banned)))
            banned = get_banned_comic_condition(user)

            if model == Collection:
                query = query.filter(not_(Collection.items.any(CollectionItem.comic.has(banned))))
            elif model == ReadingList:
                query = query.filter(not_(ReadingList.items.any(ReadingListItem.comic.has(banned))))
            elif model == PullList:
                query = query.filter(not_(PullList.items.any(PullListItem.comic.has(banned))))

    return query

@router.get("/suggestions", name="suggestions")
async def get_search_suggestions(
        field: str,
        db: SessionDep,
        current_user: CurrentUser,
        query: Annotated[str, Query(min_length=1)] = ...,
):
    """
    Autocomplete suggestions.
    OPTIMIZED: Added distinct() to prevent duplicate names from multiple joins.
    Secured for age rating
    """
    q_str = query.lower()
    results = []
    allowed_ids = _get_allowed_library_ids(current_user)

    # Helper to build base query
    def build_query(model, column):
        base = db.query(column).filter(column.ilike(f"%{q_str}%"))
        return _apply_security_scopes(base, model, current_user, allowed_ids)

    # Map fields to their models/columns
    # OPTIMIZATION: .distinct() ensures we don't get 10 copies of "Batman"
    # if he is in 10 authorized books.
    results = []

    if field == 'series':
        results = build_query(Series, Series.name).limit(10).all()

    elif field == 'library':
        results = build_query(Library, Library.name).limit(10).all()

    elif field == 'publisher':
        # Publisher is a column on Comic, so we distinct it
        results = build_query(Comic, Comic.publisher).distinct().limit(10).all()

    elif field == 'character':
        results = build_query(Character, Character.name).distinct().limit(10).all()

    elif field == 'team':
        results = build_query(Team, Team.name).distinct().limit(10).all()

    elif field in ['writer', 'penciller', 'inker', 'colorist', 'letterer', 'editor', 'cover_artist']:
        results = build_query(Person, Person.name).distinct().limit(10).all()

    elif field == 'collection':
        results = build_query(Collection, Collection.name).distinct().limit(10).all()

    elif field == 'location':
        results = build_query(Location, Location.name).distinct().limit(10).all()

    elif field == 'genre':
        results = build_query(Genre, Genre.name).distinct().limit(10).all()

    elif field == 'format':
        # Distinct query on Comic table
        results = build_query(Comic, Comic.format).distinct().limit(10).all()

    elif field == 'imprint':
        # Distinct query on Comic table
        results = build_query(Comic, Comic.imprint).distinct().limit(10).all()

    elif field == 'age_rating':
        # Suggest distinct Age Ratings present in the library
        results = build_query(Comic, Comic.age_rating).distinct().limit(10).all()

    elif field == 'language':
        # Suggest distinct Language Codes (e.g., 'en', 'jp')
        results = build_query(Comic, Comic.language_iso).distinct().limit(10).all()

    elif field == 'reading_list':
        results = build_query(ReadingList, ReadingList.name).distinct().limit(10).all()

    elif field == 'pull_list':
        # Pull List RLS is user_id based, plus Age check
        base = db.query(PullList.name).filter(PullList.name.ilike(f"%{q_str}%"),
                                              PullList.user_id == current_user.id)

        results = _apply_security_scopes(base, PullList, current_user, allowed_ids).limit(10).all()

    # Flatten list of tuples
    return [r[0] for r in results if r[0]]


def _quick_search_series(db: SessionDep, series_list: List[Series]) -> List[dict]:
    """Adds the start year, issue count and cover shown next to each series."""
    if not series_list:
        return []

    details = {
        row.series_id: row
        for row in (
            db.query(
                Volume.series_id,
                func.min(case((Comic.year > 0, Comic.year))).label("start_year"),
                func.count(Comic.id).label("issue_count"),
            )
            .join(Comic, Comic.volume_id == Volume.id)
            .filter(Volume.series_id.in_([s.id for s in series_list]))
            .group_by(Volume.series_id)
            .all()
        )
    }
    covers = get_smart_covers_by_series(
        db.query(Comic).join(Volume).join(Series),
        {s.id: s.name for s in series_list},
    )

    results = []
    for s in series_list:
        detail = details.get(s.id)
        cover = covers.get(s.id)
        results.append({
            "id": s.id,
            "name": s.name,
            "year": detail.start_year if detail else None,
            "issue_count": detail.issue_count if detail else 0,
            "thumbnail_path": get_thumbnail_url(cover.id, cover.updated_at) if cover else None,
        })
    return results


def _quick_search_issues(db: SessionDep, user: CurrentUser, q: str, limit: int) -> List[dict]:
    """
    Finds issues by title through the full-text index. Every word must start a word in the
    title or series name, with at least one in the title, so "batman joke" finds
    "Batman: The Killing Joke" but "batman" doesn't list every Batman issue.
    """
    words = re.findall(r"[^\W_]+", q)
    if not words:
        return []

    terms = [f'"{word}"*' for word in words]
    all_words = " AND ".join(f"{{title series}} : {term}" for term in terms)
    match = f"{all_words} AND {{title}} : ({' OR '.join(terms)})"

    query = (
        db.query(Comic.id, Comic.number, Comic.title, Comic.year, Comic.updated_at, Series.name.label("series_name"))
        .join(Volume, Comic.volume_id == Volume.id)
        .join(Series, Volume.series_id == Series.id)
        .filter(Comic.id.in_(text("SELECT rowid FROM comics_fts WHERE comics_fts MATCH :issue_match")))
        .params(issue_match=match)
    )
    query = filter_series_query_to_user(query, user)

    try:
        rows = query.order_by(*_closest_match_order(Comic.title, q), Series.name, Comic.id).limit(limit).all()
    except DatabaseError:
        # A missing or damaged full-text index shouldn't take the other groups down with it.
        logger.exception("Quick search could not read the full-text index")
        return []

    return [
        {
            "id": row.id,
            "name": row.title,
            "series_name": row.series_name,
            "number": row.number,
            "year": row.year,
            "thumbnail_path": get_thumbnail_url(row.id, row.updated_at),
        }
        for row in rows
    ]


@router.get("/quick", name="quick_search")
def quick_search(
        db: SessionDep,
        current_user: CurrentUser,
        q: str = Query(..., min_length=2),
        group: Annotated[Optional[List[QuickSearchGroup]], Query()] = None,
        limit: Annotated[int, Query(ge=1, le=25)] = 5,
):
    """
    Multi-model segmented search for the Omnibox.
    `group` limits the search to some groups (repeat it for several); by default all are searched.
    OPTIMIZED: Added distinct() to get_scoped_results to fix duplicate results.
    Secured
    """
    allowed_ids = _get_allowed_library_ids(current_user)
    results = {}

    def wanted(name: str) -> bool:
        return not group or name in group

    # Helper for quick search queries
    def get_scoped_results(model, name_col):
        base = db.query(model).filter(_words_match_condition(name_col, q))
        if model == PullList:
            base = base.filter(PullList.user_id == current_user.id)
        # OPTIMIZATION: distinct() is crucial here because _apply_security_scopes
        # joins to 'comics'. Without distinct, we get one row per comic appearance.
        scoped = _apply_security_scopes(base, model, current_user, allowed_ids).distinct()
        return scoped.order_by(*_closest_match_order(name_col, q)).limit(limit).all()

    if wanted("series"):
        results["series"] = _quick_search_series(db, get_scoped_results(Series, Series.name))

    if wanted("issues"):
        results["issues"] = _quick_search_issues(db, current_user, q, limit)

    for name, model in (
        ("collections", Collection),
        ("reading_lists", ReadingList),
        ("people", Person),
        ("characters", Character),
        ("teams", Team),
        ("locations", Location),
        ("pull_lists", PullList),
    ):
        if wanted(name):
            results[name] = [{"id": item.id, "name": item.name} for item in get_scoped_results(model, model.name)]

    return results
