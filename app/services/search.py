from sqlalchemy.orm import Session, joinedload
from sqlalchemy import or_, and_, case, func, not_, text, select, cast, Float
from typing import List, Dict, Any, Union, Optional
from app.models import (Comic, Volume, Series,
                        Character, Team, Location, Genre,
                        Person, ComicCredit,
                        Collection, CollectionItem,
                        ReadingList, ReadingListItem,
                        PullList, PullListItem,
                        Library, User, UserComicRating)

from app.core.comic_helpers import get_series_age_restriction, get_thumbnail_url
from app.schemas.search import SearchRequest, SearchFilter


class SearchService:
    """Service for searching comics with complex filters"""

    def __init__(self, db: Session, current_user: User):
        self.db = db
        self.user = current_user
        self._parker_rating_column = None
        self._parker_rating_count_column = None

    def _build_filtered_query(self, request: SearchRequest) -> tuple[Any, Any, bool]:
        """Build the issue-level query shared by search result projections."""
        # Start with base query joining essential tables
        self._parker_rating_column = None
        self._parker_rating_count_column = None
        query = self.db.query(Comic).join(Volume).join(Series)
        parker_stats = None
        prefer_parker_rating = self._should_prefer_parker_rating(request)

        if self._request_needs_parker_stats(request):
            parker_stats = self._build_parker_rating_subquery()
            query = query.outerjoin(parker_stats, parker_stats.c.comic_id == Comic.id)
            self._parker_rating_column = parker_stats.c.parker_rating_average
            self._parker_rating_count_column = parker_stats.c.parker_rating_count

        # 1. Apply Library Context Scope
        if hasattr(request, 'context_library_id') and request.context_library_id:
            query = query.filter(Series.library_id == request.context_library_id)

        # Keep query scoped to the requesting user's assigned libraries before any
        # saved, promoted, or deep-linked filters are applied.
        # This check was missing from here but is enforced in the quick search code.
        if not self.user.is_superuser:
            allowed_library_ids = [library.id for library in self.user.accessible_libraries]
            query = query.filter(Series.library_id.in_(allowed_library_ids))

        # --- AGE RATING SECURITY ---
        # Switch from Comic Check (Row) to Series Check (Poison Pill).
        # This ensures that if a Series is banned, ALL its issues (even safe ones) are hidden.
        age_filter = get_series_age_restriction(self.user)

        if age_filter is not None:
            query = query.filter(age_filter)
        # -----------------------------------



        # Build filter conditions
        if request.filters:
            conditions = []
            for f in request.filters:
                # Skip invalid filters
                cond = self._build_condition(f)
                if cond is not None:
                    conditions.append(cond)

            # Combine conditions with AND or OR
            if not conditions:
                pass  # No valid filters, return all (scoped by library)
            elif request.match == 'all':
                query = query.filter(and_(*conditions))
            else:  # 'any'
                query = query.filter(or_(*conditions))

        return query, parker_stats, prefer_parker_rating

    def search(self, request: SearchRequest) -> Dict[str, Any]:
        """Execute search based on request parameters."""
        query, parker_stats, prefer_parker_rating = self._build_filtered_query(request)

        # Get total count before pagination
        # Optimization: Count distinct IDs to handle joins correctly
        total = query.with_entities(func.count(func.distinct(Comic.id))).scalar()

        # Apply sorting
        query = self._apply_sorting(
            query,
            request.sort_by,
            request.sort_order,
            parker_rating_column=self._parker_rating_column,
            parker_rating_count_column=self._parker_rating_count_column,
        )

        # Apply pagination
        query = query.offset(request.offset).limit(request.limit)

        # Execute and format results
        # OPTIMIZATION: Eager load relationships to prevent N+1 in _format_comic
        query = query.options(joinedload(Comic.volume).joinedload(Volume.series))

        if parker_stats is not None:
            query = query.add_columns(
                parker_stats.c.parker_rating_average,
                parker_stats.c.parker_rating_count,
            )

            rows = query.all()
            results = [
                self._format_comic(
                    comic,
                    prefer_parker_rating=prefer_parker_rating,
                    parker_rating_average=parker_rating_average,
                    parker_rating_count=parker_rating_count,
                )
                for comic, parker_rating_average, parker_rating_count in rows
            ]
        else:
            comics = query.all()
            results = [self._format_comic(comic, prefer_parker_rating=False) for comic in comics]

        return {
            "total": total,
            "limit": request.limit,
            "offset": request.offset,
            "results": results
        }

    def search_series(self, request: SearchRequest, *, limit: int) -> list[Series]:
        """Return distinct matching series in the configured issue search order.

        Advanced Search filters are defined against individual issues.  Featured
        Rails use this projection so a series is shown once even when several of
        its issues match.  Dedupe to one single series issue so the result set is collapsed.
        Pagination is deliberately not applied before
        deduplication, otherwise one long-running series could consume the entire featured rail.
        """
        if limit < 1:
            return []

        query, _, _ = self._build_filtered_query(request)
        query = self._apply_sorting(
            query,
            request.sort_by,
            request.sort_order,
            parker_rating_column=self._parker_rating_column,
            parker_rating_count_column=self._parker_rating_count_column,
        ).options(joinedload(Comic.volume).joinedload(Volume.series))

        matching_series: list[Series] = []
        seen_series_ids: set[int] = set()
        for comic in query.yield_per(100):
            series = comic.volume.series
            if series.id in seen_series_ids:
                continue

            matching_series.append(series)
            seen_series_ids.add(series.id)
            if len(matching_series) == limit:
                break

        return matching_series

    def search_series_page(self, request: SearchRequest) -> Dict[str, Any]:
        """Return one page of series with matching issues, for Advanced Search's Series mode.

        Uses the same filters, library scoping and age restrictions as the issue search,
        then groups the matching issues by series in SQL so total and paging are by series.
        Rows are (series_id, match_count) in result order.
        """
        query, _, _ = self._build_filtered_query(request)
        grouped = query.with_entities(
            Series.id.label("series_id"),
            func.count(func.distinct(Comic.id)).label("match_count"),
        ).group_by(Series.id)

        total = self.db.query(func.count()).select_from(grouped.subquery()).scalar()

        sort_column = self._series_sort_column(request.sort_by)
        primary_order = sort_column.desc() if request.sort_order == 'desc' else sort_column.asc()
        rows = (
            grouped.order_by(primary_order, Series.name.asc(), Series.id.asc())
            .offset(request.offset)
            .limit(request.limit)
            .all()
        )

        return {
            "total": total,
            "limit": request.limit,
            "offset": request.offset,
            "rows": [(row.series_id, row.match_count) for row in rows],
        }

    def _series_sort_column(self, sort_by: str):
        """Series-level equivalent of an issue sort, using the series' matching issues."""
        if sort_by == 'created':
            return func.max(Comic.created_at)
        if sort_by == 'updated':
            return func.max(Comic.updated_at)
        if sort_by == 'year':
            return func.min(case((Comic.year > 0, Comic.year)))
        if sort_by == 'rating':
            return func.avg(Comic.community_rating)
        if sort_by == 'parker_rating' and self._parker_rating_column is not None:
            return func.avg(self._parker_rating_column)
        # Issue Title and Page Count have no series equivalent
        return Series.name

    def _build_condition(self, filter: SearchFilter):
        """Build a SQLAlchemy condition from a filter"""
        field = filter.field
        operator = filter.operator
        value = filter.value

        # Handle "is_empty" / "is_not_empty" (No value needed)
        if operator == 'is_empty':
            return self._build_empty_condition(field, True)
        elif operator == 'is_not_empty':
            return self._build_empty_condition(field, False)

        # For other operators, value is required
        if value is None:
            return None

        # --- ROUTING LOGIC ---

        # --- 0. FTS Routing (High Priority) ---
        # Intercept "Any" and "Summary" first
        if field == 'any':
            return self._build_fts_condition(value, 'contains')
        # We route 'summary' here to use the fast index
        elif field == 'summary':
            return self._build_fts_condition(value, operator)

        # 1. Simple Fields (Direct columns on Comic or Series)
        elif field == 'series':
            return self._build_simple_field_condition(Series.name, operator, value)
        elif field == 'library':
            # Join is already implicit via Series -> Library, or we add explicit join if needed
            # But usually filtering by Series.library.name works if joined.
            # For safety, let's assume we might need to join Library if not already.
            # Ideally, ensure query joins Library if filtering by it.
            # Simplification: We filter on Library Name
            library_condition = self._build_simple_field_condition(Library.name, operator, value)
            if library_condition is None:
                return None
            return Series.library.has(library_condition)

        elif field in ['title', 'number', 'publisher', 'imprint', 'format',
                       'series_group', 'web',
                       'age_rating', 'language']:
            # Map string field name to Column object
            col_map = {
                'title': Comic.title,
                'number': Comic.number,
                'publisher': Comic.publisher,
                'imprint': Comic.imprint,
                'format': Comic.format,
                'series_group': Comic.series_group,
                'summary': Comic.summary,
                'web': Comic.web,
                'age_rating': Comic.age_rating,
                'language': Comic.language_iso,
            }
            return self._build_simple_field_condition(col_map[field], operator, value)
        elif field == 'year':
            return self._build_numeric_field_condition(Comic.year, operator, value)
        elif field == 'rating':
            return self._build_numeric_field_condition(Comic.community_rating, operator, value)
        elif field == 'parker_rating':
            if self._parker_rating_column is None:
                return None
            return self._build_numeric_field_condition(self._parker_rating_column, operator, value)

        # 2. Credits (Writer, Penciller, etc.)
        elif field in ['writer', 'penciller', 'inker', 'colorist', 'letterer', 'cover_artist', 'editor']:
            return self._build_credit_condition(field, operator, value)

        # 3. Tags (Many-to-Many)
        elif field == 'character':
            return self._build_tag_condition(Comic.characters, Character.name, operator, value)
        elif field == 'team':
            return self._build_tag_condition(Comic.teams, Team.name, operator, value)
        elif field == 'location':
            return self._build_tag_condition(Comic.locations, Location.name, operator, value)
        elif field == 'genre':
            return self._build_tag_condition(Comic.genres, Genre.name, operator, value)

        # 4. Collections / Reading Lists / Pull Lists
        elif field == 'collection':
            return self._build_collection_condition(operator, value)
        elif field == 'reading_list':
            return self._build_reading_list_condition(operator, value)
        elif field == 'pull_list':
            return self._build_pull_list_condition(operator, value)

        return None

    @staticmethod
    def _coerce_numeric_value(value) -> Optional[float]:
        try:
            return float(value)
        except (TypeError, ValueError):
            return None

    @classmethod
    def _build_numeric_field_condition(cls, column, operator, value):
        values = value if isinstance(value, list) else [value]
        numeric_values = [cls._coerce_numeric_value(v) for v in values]
        numeric_values = [v for v in numeric_values if v is not None]

        if not numeric_values:
            return None

        single_val = numeric_values[0]

        if operator == 'equal':
            return column == single_val
        elif operator == 'not_equal':
            return column != single_val
        elif operator == 'at_least':
            return column >= single_val
        elif operator == 'at_most':
            return column <= single_val

        return None

    @staticmethod
    def _build_simple_field_condition(column, operator, value, needs_join=None):
        """Build condition for simple fields"""
        # Note: 'needs_join' is a hint for complex queries, but SQLAlchemy often auto-resolves
        # if the relationship path is clear.

        # Ensure value is list for list-based operators
        values = [v for v in (value if isinstance(value, list) else [value]) if v is not None]
        if not values:
            return None
        single_val = values[0] if values else None

        if operator == 'equal':
            if len(values) > 1:
                return column.in_(values)
            return column == single_val
        elif operator == 'not_equal':
            if len(values) > 1:
                return ~column.in_(values)
            return column != single_val

        elif operator == 'contains':
            # Case-insensitive partial match
            return or_(*[column.ilike(f"%{v}%") for v in values])
        elif operator == 'does_not_contain':
            return ~or_(*[column.ilike(f"%{v}%") for v in values])
        elif operator == 'must_contain':
            return and_(*[column.ilike(f"%{v}%") for v in values])

        return None

    @staticmethod
    def _build_credit_condition(role: str, operator: str, value):
        """Build condition for credits using subqueries"""
        values = value if isinstance(value, list) else [value]

        # Helper to build the inner "Person Name" check
        def person_check(val):
            return ComicCredit.person.has(Person.name.ilike(f"%{val}%"))

        if operator == 'equal':  # Exact match on name
            return Comic.credits.any(and_(ComicCredit.role == role, ComicCredit.person.has(Person.name == values[0])))

        elif operator == 'not_equal':  # Exact exclusion on name
            return ~Comic.credits.any(
                and_(ComicCredit.role == role, ComicCredit.person.has(Person.name.in_(values)))
            )

        elif operator == 'contains': # OR Logic: Has "Moore" OR "Morrison"
            checks = [person_check(v) for v in values]
            return Comic.credits.any(and_(ComicCredit.role == role, or_(*checks)))

        elif operator == 'does_not_contain':
            # NOT (Has "Moore" OR Has "Morrison")
            checks = [person_check(v) for v in values]
            return ~Comic.credits.any(and_(ComicCredit.role == role, or_(*checks)))

        elif operator == 'must_contain': # AND Logic: Has "Moore" AND Has "Gibbons"
            # Requires multiple EXISTS clauses
            conditions = []
            for v in values:
                conditions.append(Comic.credits.any(and_(ComicCredit.role == role, person_check(v))))
            return and_(*conditions)

        return None

    @staticmethod
    def _build_tag_condition(relationship, name_column, operator, value):
        """Generic builder for Many-to-Many tags (Characters, Teams, Locations)"""
        values = value if isinstance(value, list) else [value]

        if operator == 'equal':
            return relationship.any(name_column == values[0])

        elif operator == 'contains': # OR
            return relationship.any(name_column.in_(values)) # Exact match from list
            # OR if you want partial match:
            # checks = [name_column.ilike(f"%{v}%") for v in values]
            # return relationship.any(or_(*checks))

        elif operator == 'does_not_contain' or operator == 'not_equal':
            return ~relationship.any(name_column.in_(values))

        elif operator == 'must_contain': # AND
            conditions = [relationship.any(name_column == v) for v in values]
            return and_(*conditions)

        return None

    @staticmethod
    def _build_collection_condition(operator: str, value):
        """Build condition for collections"""
        values = SearchService._coerce_filter_values(value)
        if operator != 'is_empty' and operator != 'is_not_empty' and not values:
            return None

        is_collection_metadata_enabled = Comic.volume.has(
            Volume.series.has(Series.library.has(Library.parse_collections == True))
        )
        name_condition = SearchService._build_name_match_condition(Collection.name, operator, values)

        if operator in ['equal', 'contains']:
            return and_(
                is_collection_metadata_enabled,
                Comic.collection_items.any(
                    CollectionItem.collection.has(name_condition)
                ),
            )
        elif operator in ['not_equal', 'does_not_contain']:
            return or_(
                ~is_collection_metadata_enabled,
                ~Comic.collection_items.any(
                    CollectionItem.collection.has(name_condition)
                ),
            )
        elif operator == 'must_contain':
            conditions = [
                Comic.collection_items.any(
                    CollectionItem.collection.has(Collection.name == v)
                )
                for v in values
            ]
            return and_(
                is_collection_metadata_enabled,
                *conditions,
            )

        return None

    @staticmethod
    def _build_reading_list_condition(operator: str, value):
        """Build condition for reading lists"""
        values = SearchService._coerce_filter_values(value)
        if operator != 'is_empty' and operator != 'is_not_empty' and not values:
            return None

        is_reading_list_metadata_enabled = Comic.volume.has(
            Volume.series.has(Series.library.has(Library.parse_reading_lists == True))
        )
        name_condition = SearchService._build_name_match_condition(ReadingList.name, operator, values)

        if operator in ['equal', 'contains']:
            return and_(
                is_reading_list_metadata_enabled,
                Comic.reading_list_items.any(
                    ReadingListItem.reading_list.has(name_condition)
                ),
            )
        elif operator in ['not_equal', 'does_not_contain']:
            return or_(
                ~is_reading_list_metadata_enabled,
                ~Comic.reading_list_items.any(
                    ReadingListItem.reading_list.has(name_condition)
                ),
            )
        elif operator == 'must_contain':
            conditions = [
                Comic.reading_list_items.any(
                    ReadingListItem.reading_list.has(ReadingList.name == v)
                )
                for v in values
            ]
            return and_(
                is_reading_list_metadata_enabled,
                *conditions,
            )

        return None

    def _build_empty_condition(self, field: str, is_empty: bool):
        """Build condition for checking if field is empty/null"""

        text_field_map = {
            'title': Comic.title,
            'publisher': Comic.publisher,
            'imprint': Comic.imprint,
            'format': Comic.format,
            'series_group': Comic.series_group,
            'summary': Comic.summary,
            'web': Comic.web,
            'age_rating': Comic.age_rating,
            'language': Comic.language_iso,
        }
        nullable_field_map = {
            'year': Comic.year,
            'rating': Comic.community_rating,
        }

        if field == 'parker_rating':
            if self._parker_rating_column is None:
                return None
            if is_empty:
                return self._parker_rating_column.is_(None)
            return self._parker_rating_column.isnot(None)

        # For relationship fields
        if field == 'character':
            return ~Comic.characters.any() if is_empty else Comic.characters.any()
        elif field == 'team':
            return ~Comic.teams.any() if is_empty else Comic.teams.any()
        elif field == 'location':
            return ~Comic.locations.any() if is_empty else Comic.locations.any()
        elif field == 'genre':
            return ~Comic.genres.any() if is_empty else Comic.genres.any()
        elif field == 'collection':
            is_collection_metadata_enabled = Comic.volume.has(
                Volume.series.has(Series.library.has(Library.parse_collections == True))
            )
            if is_empty:
                return or_(~is_collection_metadata_enabled, ~Comic.collection_items.any())
            return and_(is_collection_metadata_enabled, Comic.collection_items.any())
        elif field == 'reading_list':
            is_reading_list_metadata_enabled = Comic.volume.has(
                Volume.series.has(Series.library.has(Library.parse_reading_lists == True))
            )
            if is_empty:
                return or_(~is_reading_list_metadata_enabled, ~Comic.reading_list_items.any())
            return and_(is_reading_list_metadata_enabled, Comic.reading_list_items.any())
        elif field in ['writer', 'penciller', 'inker', 'colorist', 'letterer', 'cover_artist', 'editor']:
            if is_empty:
                return ~Comic.credits.any(ComicCredit.role == field)
            else:
                return Comic.credits.any(ComicCredit.role == field)
        elif field == 'pull_list':
            in_own_list = Comic.pull_list_items.any(
                PullListItem.pull_list.has(PullList.user_id == self.user.id)
            )
            return ~in_own_list if is_empty else in_own_list

        # For simple fields
        column = text_field_map.get(field)
        if column is not None:
            if is_empty:
                return or_(column.is_(None), column == '')
            else:
                return and_(column.isnot(None), column != '')

        column = nullable_field_map.get(field)
        if column is not None:
            if is_empty:
                return column.is_(None)
            else:
                return column.isnot(None)

        return None


    def _build_pull_list_condition(self, operator: str, value):
        """Build condition for pull lists"""
        values = self._coerce_filter_values(value)
        if operator != 'is_empty' and operator != 'is_not_empty' and not values:
            return None

        # Helper for common logic: Name match AND User match
        def scope_check(name_condition):
            return and_(PullList.user_id == self.user.id, name_condition)

        name_condition = self._build_name_match_condition(PullList.name, operator, values)

        if operator in ['equal', 'contains']:
            return Comic.pull_list_items.any(
                PullListItem.pull_list.has(scope_check(name_condition))
            )
        elif operator in ['not_equal', 'does_not_contain']:
            return ~Comic.pull_list_items.any(
                PullListItem.pull_list.has(scope_check(name_condition))
            )
        elif operator == 'must_contain':
            conditions = [
                Comic.pull_list_items.any(
                    PullListItem.pull_list.has(scope_check(PullList.name == v))
                )
                for v in values
            ]
            return and_(*conditions)

        return None

    @staticmethod
    def _coerce_filter_values(value) -> list:
        return [v for v in (value if isinstance(value, list) else [value]) if v is not None]

    @staticmethod
    def _build_name_match_condition(column, operator: str, values: list):
        if not values:
            return None

        if operator == 'equal':
            return column == values[0]
        elif operator == 'not_equal':
            return column.in_(values)
        elif operator == 'contains':
            if len(values) > 1:
                return column.in_(values)
            return column.ilike(f"%{values[0]}%")
        elif operator == 'does_not_contain':
            return or_(*[column.ilike(f"%{v}%") for v in values])

        return None

    def _build_fts_condition(self, value, operator='contains'):
        """
        Builds a high-performance Full Text Search condition.
        Returns: Comic.id IN (SELECT rowid FROM comics_fts ...)
        """
        if not value:
            return None

        # 1. Prepare Terms based on Operator
        fts_query = ""
        if operator == 'must_contain' and isinstance(value, list):
            # AND Logic: "term1" AND "term2"
            # matches rows containing BOTH
            sanitized = [f'"{v}"' for v in value]
            fts_query = " AND ".join(sanitized)
        elif isinstance(value, list):
            # Fallback for lists (usually OR logic)
            # "term1" OR "term2"
            sanitized = [f'"{v}"' for v in value]
            fts_query = " OR ".join(sanitized)
        else:
            # Single Value (Standard)
            term = str(value)
            # Wrap in quotes to handle spaces safely (e.g. "Spider Man")
            # Add wildcard only for standard 'contains/equal' to be helpful
            # * for prefix matching (e.g. "Amaz*" finds "Amazing")
            # For specific exclusions, maybe exact match is better, but prefix is usually expected
            fts_query = f'"{term}" *'


        # 2. The Subquery
        # "Find the IDs of all comics where our indexed text matches the term"
        # rowid in FTS maps to Comic.id because of content_rowid='id'
        subquery = text("SELECT rowid FROM comics_fts WHERE comics_fts MATCH :term")

        # 3. Execution & ID List
        # We execute the subquery immediately to get the IDs.
        # (SQLAlchemy 1.4+ can usually nest this better, but for FTS/Virtual tables
        # explicit execution is often safer/clearer).
        try:
            matched_ids = self.db.execute(subquery, {"term": fts_query}).scalars().all()
        except Exception:
            # Fallback if table doesn't exist or query fails
            return None

        # 4. Handle Negative Operators (Invert the ID list)
        if operator in ['does_not_contain', 'not_equal']:
            if not matched_ids:
                # If "not containing X", and we found ZERO comics with X,
                # then ALL comics are valid. Return None (no filter).
                return None

            # Return: ID NOT IN (matches)
            return ~Comic.id.in_(matched_ids)

        # 5. Handle Positive Operators
        if not matched_ids:
            # Found nothing, so return a False condition
            return Comic.id == -1

        # 4. Return Condition
        return Comic.id.in_(matched_ids)


    @staticmethod
    def _build_parker_rating_subquery():
        return (
            select(
                UserComicRating.comic_id.label("comic_id"),
                func.avg(UserComicRating.rating).label("parker_rating_average"),
                func.count(UserComicRating.user_id).label("parker_rating_count"),
            )
            .group_by(UserComicRating.comic_id)
            .subquery()
        )

    @staticmethod
    def _should_prefer_parker_rating(request: SearchRequest) -> bool:
        if request.sort_by == 'parker_rating':
            return True
        return any(filter_item.field == 'parker_rating' for filter_item in request.filters)

    @staticmethod
    def _request_needs_parker_stats(request: SearchRequest) -> bool:
        if request.sort_by == 'parker_rating':
            return True
        return any(filter_item.field == 'parker_rating' for filter_item in request.filters)

    @staticmethod
    def _apply_sorting(
        query,
        sort_by: str,
        sort_order: str,
        parker_rating_column=None,
        parker_rating_count_column=None,
    ):
        if sort_by == 'series':
            col = Series.name
            effective_sort_by = 'series'
        elif sort_by == 'year':
            col = Comic.year
            effective_sort_by = 'year'
        elif sort_by == 'title':
            col = Comic.title
            effective_sort_by = 'title'
        elif sort_by == 'page_count':
            col = Comic.page_count
            effective_sort_by = 'page_count'
        elif sort_by == 'rating':
            col = Comic.community_rating
            effective_sort_by = 'rating'
        elif sort_by == 'parker_rating' and parker_rating_column is not None:
            col = parker_rating_column
            effective_sort_by = 'parker_rating'
        elif sort_by == 'updated':
            col = Comic.updated_at
            effective_sort_by = 'updated'
        elif sort_by == 'created':  # (Explicit)
            col = Comic.created_at
            effective_sort_by = 'created'
        else:
            col = Comic.created_at # Default fallback
            effective_sort_by = 'created'

        if sort_order == 'desc':
            # Primary Sort
            query = query.order_by(col.desc())
        else:
            query = query.order_by(col.asc())

        issue_order = [
            Volume.volume_number.asc(),
            cast(Comic.number, Float).asc(),
            Comic.number.asc(),
            Comic.id.asc(),
        ]

        # SECONDARY SORT (Stability)
        # Ties are common across dates, years, ratings, counts, and names.
        # Keep paging deterministic with the familiar Series -> Volume -> Issue order.
        if effective_sort_by == 'parker_rating':
            if parker_rating_count_column is not None:
                query = query.order_by(
                    parker_rating_count_column.desc(),
                    Series.name.asc(),
                    *issue_order,
                )
            else:
                query = query.order_by(Series.name.asc(), *issue_order)
        elif effective_sort_by == 'series':
            query = query.order_by(*issue_order)
        elif effective_sort_by in ['rating', 'year', 'page_count', 'title', 'updated', 'created']:
            query = query.order_by(Series.name.asc(), *issue_order)

        return query

    @staticmethod
    def _format_comic(
        comic: Comic,
        *,
        prefer_parker_rating: bool = False,
        parker_rating_average: Optional[float] = None,
        parker_rating_count: Optional[int] = None,
    ) -> dict:
        """Format comic for response grid"""

        parker_average = float(parker_rating_average) if parker_rating_average is not None else None
        parker_count = int(parker_rating_count or 0)

        if prefer_parker_rating and parker_average is not None and parker_average > 0:
            rating_mode = "parker"
            rating_value = parker_average
            rating_label = "Parker Rating"
        elif prefer_parker_rating:
            rating_mode = "none"
            rating_value = None
            rating_label = None
        elif comic.community_rating and comic.community_rating > 0:
            rating_mode = "source"
            rating_value = comic.community_rating
            rating_label = "Source Rating"
        else:
            rating_mode = "none"
            rating_value = None
            rating_label = None

        return {
            "id": comic.id,
            "series": comic.volume.series.name,
            "volume": comic.volume.volume_number,
            "number": comic.number,
            "title": comic.title,
            "year": comic.year,
            "publisher": comic.publisher,
            "format": comic.format,
            "thumbnail_path": get_thumbnail_url(comic.id, comic.updated_at),
            "community_rating": comic.community_rating,
            "parker_rating_average": parker_average,
            "parker_rating_count": parker_count,
            "rating_mode": rating_mode,
            "rating_value": rating_value,
            "rating_label": rating_label,
        }
