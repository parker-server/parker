from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile, status
from fastapi.responses import Response, FileResponse
from sqlalchemy import Float, func, case, or_
from sqlalchemy.orm import Session, joinedload, selectinload
from typing import List, Annotated, Literal
from pathlib import Path
from io import BytesIO
import re
import random
from pydantic import BaseModel, Field
from PIL import Image

from app.core import setting_keys
from app.core.comic_helpers import (get_reading_time, get_format_sort_index, get_issue_number_sort_keys,
                                    REVERSE_NUMBERING_SERIES,
                                    assert_user_can_view_comic, get_comic_age_restriction,
                                    get_series_age_restriction, get_thumbnail_url, get_thumbnail_hash,
                                    user_can_download)
from app.api.deps import SessionDep, CurrentUser, ComicDep, AdminUser, release_db_connection
from app.api.home import _serialize_series_rail_items
from app.config import settings

from app.models.comic import Comic, Volume
from app.models.series import Series
from app.models.credits import Person, ComicCredit
from app.models.reading_list import ReadingList, ReadingListItem
from app.models.collection import Collection, CollectionItem
from app.models.pull_list import PullList, PullListItem
from app.models.bookmark import Bookmark
from app.models.reading_progress import ReadingProgress
from app.models.interactions import UserComicRating
from app.routers.opds import get_opds_acquisition_type, get_opds_download_filename


from app.schemas.search import SearchRequest, SearchResponse, SeriesSearchResponse
from app.schemas.comic import (ComicCoverOptionsResponse, ComicCoverPage, ComicCoverPageUpdate,
                               ComicDetailBookmark, ComicDetailResponse)
from app.schemas.external_review import ExternalReviewsResponse
from app.services.archive import ComicArchive
from app.services.search import SearchService
from app.services.comic_ratings import build_parker_rating_state
from app.services.external_reviews import (
    ExternalReviewService,
)
from app.services.scan_manager import scan_manager
from app.services.settings_service import SettingsService
from app.services.social_insights import get_visible_comic_reader_count
from app.services.thumbnailer import ThumbnailService



router = APIRouter()

COVER_MANIFEST_PAGE_SIZE = 60

# Manual cover picker: how many leading pages to offer, and upload limits
COVER_CANDIDATE_PAGE_LIMIT = 12
COVER_UPLOAD_MAX_BYTES = 10 * 1024 * 1024
COVER_UPLOAD_CONTENT_TYPES = {"image/jpeg", "image/png", "image/webp"}
COVER_UPLOAD_EXTENSIONS = {"JPEG": "jpg", "PNG": "png", "WEBP": "webp"}


class ComicRatingUpdate(BaseModel):
    rating: int = Field(..., ge=1, le=5)

# --- SECURITY HELPER ---
def filter_by_user_access(query, user: CurrentUser):
    """
    Applies Row Level Security (RLS) to a query involving Comics/Series.
    Assumes the query can resolve Series.library_id (requires joins if not already present).
    """
    if user.is_superuser:
        return query

    allowed_ids = [lib.id for lib in user.accessible_libraries]
    return query.filter(Series.library_id.in_(allowed_ids))

def natural_sort_key(s):
    """Sorts 'Issue 1' before 'Issue 10' and handles '10a'"""
    return [int(text) if text.isdigit() else text.lower()
            for text in re.split('([0-9]+)', str(s))]


def alpha_sort_key(value: str) -> str:
    """Case-insensitive alphabetical sort key for detail metadata."""
    return value.casefold() if isinstance(value, str) else str(value).casefold()


def _ensure_user_can_view_comic(current_user: CurrentUser, comic: Comic):
    """
    Applies the same age restriction logic used by the detail endpoint.
    """
    assert_user_can_view_comic(comic, current_user)


def _get_web_link_presentation(web_url: str | None) -> tuple[str | None, str | None]:
    """Returns the label and tooltip copy for a comic metadata web link."""
    if not web_url:
        return None, None

    if "comicvine" in web_url.lower():
        return "ComicVine", "View on ComicVine"

    return "Web Link", "Open web link"


def _external_reviews_enabled(db: Session) -> bool:
    return bool(SettingsService(db).get(setting_keys.INTEGRATIONS_EXTERNAL_REVIEWS_ENABLED))

@router.post("/search", response_model=SearchResponse, name="search")
def search_comics(request: SearchRequest, db: SessionDep, current_user: CurrentUser):
    """
    Search comics with complex filters

    Example request:
```json
    {
      "match": "all",
      "filters": [
        {"field": "character", "operator": "contains", "value": ["Batman", "Superman"]},
        {"field": "year", "operator": "equal", "value": 1985},
        {"field": "publisher", "operator": "equal", "value": "DC Comics"}
      ],
      "sort_by": "year",
      "sort_order": "desc",
      "limit": 50
    }
```
    """
    search_service = SearchService(db, current_user)
    results = search_service.search(request)
    return results

@router.post("/search/series", response_model=SeriesSearchResponse, name="search_series")
def search_series(request: SearchRequest, db: SessionDep, current_user: CurrentUser):
    """
    Search with the same filters as /search, but return one result per series
    that has matching issues, with how many of its issues matched.
    """
    page = SearchService(db, current_user).search_series_page(request)
    series_ids = [series_id for series_id, _ in page["rows"]]
    match_counts = dict(page["rows"])

    series_by_id = {s.id: s for s in db.query(Series).filter(Series.id.in_(series_ids)).all()}
    items = _serialize_series_rail_items(db, [series_by_id[series_id] for series_id in series_ids])
    for item in items:
        item["match_count"] = match_counts[item["id"]]

    return {
        "total": page["total"],
        "limit": page["limit"],
        "offset": page["offset"],
        "results": items,
    }

@router.get("/{comic_id}", response_model=ComicDetailResponse, name="detail")
def get_comic(comic_id: int, db: SessionDep, current_user: CurrentUser):
    """
    Get a specific comic with all metadata.
    OPTIMIZED: Uses 'selectinload' for lists to prevent Cartesian Product explosion.
    """

    # 1. Fetch Comic with optimized loading strategy
    # - joinedload: Good for "One-to-One" or "Many-to-One" (Parents) -> JOINs in SQL
    # - selectinload: Good for "One-to-Many" (Lists) -> Separate fast queries
    comic = db.query(Comic).options(
        # Parents: Join them (1 row)
        joinedload(Comic.volume).joinedload(Volume.series).joinedload(Series.library),
        joinedload(Comic.library_root),

        # Children/Lists: Select them separately to avoid 10x10x10 row explosion
        selectinload(Comic.credits).joinedload(ComicCredit.person),  # Keep person joined to credit
        selectinload(Comic.characters),
        selectinload(Comic.teams),
        selectinload(Comic.locations),
        selectinload(Comic.genres)
    ).filter(Comic.id == comic_id).first()

    if not comic:
        raise HTTPException(status_code=404, detail="Comic not found")

    # 2. Security Check (Manual RLS since we aren't using the dependency)
    if not current_user.is_superuser:
        allowed_libs = {l.id for l in current_user.accessible_libraries}
        if comic.volume.series.library_id not in allowed_libs:
            raise HTTPException(status_code=404, detail="Comic not found")

    # --- AGE RATING CHECK ---
    # We have the comic loaded. We can check python side to save a query.
    _ensure_user_can_view_comic(current_user, comic)
    # ------------------------



    # Calculate Reading Time
    total_pages = comic.page_count or 0
    read_time = get_reading_time(total_pages)

    # Build credits dictionary by role
    # This loop is now safe (in-memory) because we eager loaded credits+persons
    credits = {}
    for credit in comic.credits:
        if credit.role not in credits:
            credits[credit.role] = []
        credits[credit.role].append(credit.person.name)

    # Check Progress
    read_status = "new"
    progress = db.query(ReadingProgress).filter(
        ReadingProgress.comic_id == comic.id,
        ReadingProgress.user_id == current_user.id
    ).first()

    if progress and progress.completed:
        read_status = "completed"
    # If started but not finished, show "Continue"
    elif progress and not progress.completed and progress.current_page > 0:
        read_status = "in_progress"
    resume_page = progress.current_page if progress and not progress.completed and progress.current_page > 0 else None

    bookmarks = (
        db.query(Bookmark)
        .filter(
            Bookmark.user_id == current_user.id,
            Bookmark.comic_id == comic.id,
        )
        .order_by(Bookmark.page_index.asc())
        .all()
    )
    stack_membership_count = (
        db.query(PullListItem)
        .join(PullList, PullList.id == PullListItem.pull_list_id)
        .filter(
            PullList.user_id == current_user.id,
            PullListItem.comic_id == comic.id,
        )
        .count()
    )

    parker_rating = build_parker_rating_state(db, comic.id, current_user.id)
    parker_readers_count = get_visible_comic_reader_count(db, comic.id)

    web_label, web_title = _get_web_link_presentation(comic.web)

    return ComicDetailResponse(
        id=comic.id,
        filename=comic.filename,
        file_path=comic.absolute_path if current_user.is_superuser else None,
        file_size=comic.file_size,
        thumbnail_hash=get_thumbnail_hash(comic.updated_at),

        library_id=comic.volume.series.library_id,
        library_name=comic.volume.series.library.name,

        series_id=comic.volume.series.id,
        series=comic.volume.series.name,
        volume=comic.volume.volume_number,
        number=comic.number,
        title=comic.title,
        summary=comic.summary,
        web=comic.web,
        web_label=web_label,
        web_title=web_title,
        notes=comic.notes,

        year=comic.year,
        month=comic.month,
        day=comic.day,

        credits=credits,

        publisher=comic.publisher,
        imprint=comic.imprint,
        format=comic.format,
        series_group=comic.series_group,

        page_count=comic.page_count,
        read_time=read_time,
        scan_information=comic.scan_information,

        age_rating=comic.age_rating,
        language_iso=comic.language_iso,
        community_rating=comic.community_rating,
        source_rating=comic.community_rating,

        characters=sorted((c.name for c in comic.characters), key=alpha_sort_key),
        teams=sorted((t.name for t in comic.teams), key=alpha_sort_key),
        locations=sorted((l.name for l in comic.locations), key=alpha_sort_key),
        genres=sorted((g.name for g in comic.genres), key=alpha_sort_key),

        alternate_series=comic.alternate_series,
        alternate_number=comic.alternate_number,
        story_arc=comic.story_arc,

        created_at=comic.created_at,
        updated_at=comic.updated_at,

        read_status=read_status,
        resume_page=resume_page,
        stack_membership_count=stack_membership_count,
        bookmarks=[
            ComicDetailBookmark(
                id=bookmark.id,
                page_index=bookmark.page_index,
                label=bookmark.label,
            )
            for bookmark in bookmarks
        ],

        color_palette=comic.color_palette,

        parker_rating_average=parker_rating["parker_rating_average"],
        parker_rating_count=parker_rating["parker_rating_count"],
        user_rating=parker_rating["user_rating"],
        parker_readers_count=parker_readers_count,
        is_admin=current_user.is_superuser,
    )


@router.put("/{comic_id}/rating", name="set_rating")
def set_comic_rating(
        comic: ComicDep,
        payload: ComicRatingUpdate,
        db: SessionDep,
        current_user: CurrentUser
):
    _ensure_user_can_view_comic(current_user, comic)

    rating = db.query(UserComicRating).filter(
        UserComicRating.comic_id == comic.id,
        UserComicRating.user_id == current_user.id,
    ).first()

    if rating:
        rating.rating = payload.rating
    else:
        rating = UserComicRating(
            comic_id=comic.id,
            user_id=current_user.id,
            rating=payload.rating,
        )
        db.add(rating)

    db.commit()
    return build_parker_rating_state(db, comic.id, current_user.id)


@router.delete("/{comic_id}/rating", name="delete_rating")
def delete_comic_rating(
        comic: ComicDep,
        db: SessionDep,
        current_user: CurrentUser
):
    _ensure_user_can_view_comic(current_user, comic)

    rating = db.query(UserComicRating).filter(
        UserComicRating.comic_id == comic.id,
        UserComicRating.user_id == current_user.id,
    ).first()

    if rating:
        db.delete(rating)
        db.commit()

    return build_parker_rating_state(db, comic.id, current_user.id)


@router.get("/{comic_id}/external-reviews", response_model=ExternalReviewsResponse, name="external_reviews")
def get_external_reviews(
        comic: ComicDep,
        db: SessionDep,
        current_user: CurrentUser,
):
    _ensure_user_can_view_comic(current_user, comic)

    enabled = _external_reviews_enabled(db)
    service = ExternalReviewService(db)
    lookup = service.get_lookup(comic.id)

    if not enabled:
        return service.response_for_lookup(None, enabled=False)

    lookup = service.normalize_lookup_policy(lookup, comic)

    if service.should_refresh(lookup):
        lookup, refresh_claimed = service.claim_refresh(comic.id)
    else:
        refresh_claimed = False

    if refresh_claimed:
        # Runs in the background job queue's enrichment lane, not in this worker
        scan_manager.add_external_review_task(comic.id)

    return service.response_for_lookup(lookup, enabled=True)


@router.get("/{comic_id}/thumbnail", name="thumbnail")
def get_comic_thumbnail(
        comic_id: int,
        db: SessionDep,
        current_user: CurrentUser
):
    """
    Get the thumbnail for a comic.
    Serves from storage/cover.
    """
    # 1. Base Query
    comic = (
        db.query(Comic)
        .options(joinedload(Comic.volume).joinedload(Volume.series))
        .filter(Comic.id == comic_id)
        .first()
    )

    if not comic:
        # We return 404 here to prevent leaking existence of the comic
        raise HTTPException(status_code=404, detail="Comic not found")

    assert_user_can_view_comic(comic, current_user, hide_denied=True)

    last_mod = int(comic.updated_at.timestamp()) if comic.updated_at else 0
    etag = f'"{comic_id}-{last_mod}"'

    thumb_path = None

    # 2. Layer 1: Check the path stored in the Database
    if comic.thumbnail_path:
        db_path = Path(comic.thumbnail_path)
        if db_path.exists():
            thumb_path = db_path

    if not thumb_path:
        # 3. Layer 2: Check the "Standard" path (Self-Healing fallback)
        # This handles cases where the DB is NULL or points to a file that was deleted.
        standard_path = Path(f"./storage/cover/comic_{comic.id}.webp")
        if standard_path.exists():
            thumb_path = standard_path

    if thumb_path:
        response = FileResponse(
            thumb_path,
            media_type="image/webp",
            headers={
                "ETag": etag,
                "Cache-Control": "public, max-age=31536000",  # 1 year
                "Vary": "Accept-Encoding"
            }
        )
        release_db_connection(db)
        return response
    else:
        # Return a placeholder or 404
        raise HTTPException(status_code=404, detail="Could not find thumbnail")


# --- MANUAL COVER OVERRIDE (admin) ---
def _get_comic_for_cover(db: Session, comic_id: int) -> Comic:
    comic = (
        db.query(Comic)
        .options(joinedload(Comic.library_root))
        .filter(Comic.id == comic_id)
        .first()
    )
    if not comic:
        raise HTTPException(status_code=404, detail="Comic not found")
    return comic


def _get_archive_pages(comic: Comic) -> list[str]:
    file_path = Path(comic.absolute_path)
    if not file_path.is_file():
        raise HTTPException(status_code=404, detail="Comic file not found")
    try:
        with ComicArchive(file_path) as archive:
            return archive.get_pages()
    except Exception:
        raise HTTPException(status_code=422, detail="Could not read the comic archive")


def _build_cover_options(comic: Comic, pages: list[str]) -> ComicCoverOptionsResponse:
    if comic.cover_override_image:
        mode = "image"
    elif comic.cover_override_page:
        mode = "page"
    else:
        mode = "auto"

    selected_page_index = None
    if comic.cover_override_page in pages:
        selected_page_index = pages.index(comic.cover_override_page)

    return ComicCoverOptionsResponse(
        mode=mode,
        selected_page=comic.cover_override_page,
        selected_page_index=selected_page_index,
        total_pages=len(pages),
        pages=[
            ComicCoverPage(index=index, filename=filename)
            for index, filename in enumerate(pages[:COVER_CANDIDATE_PAGE_LIMIT])
        ],
        thumbnail_hash=get_thumbnail_hash(comic.updated_at),
    )


def _remove_cover_override_image(comic: Comic) -> None:
    if comic.cover_override_image:
        Path(comic.cover_override_image).unlink(missing_ok=True)
    comic.cover_override_image = None


def _regenerate_cover(db: Session, comic: Comic, pages: list[str]) -> ComicCoverOptionsResponse:
    # Commits the override along with the new thumbnail and palette
    ThumbnailService(db).process_comic_thumbnail(comic)
    return _build_cover_options(comic, pages)


@router.get("/{comic_id}/cover", response_model=ComicCoverOptionsResponse, name="cover_options")
def get_cover_options(comic_id: int, db: SessionDep, admin: AdminUser):
    """List the first pages of the archive as cover candidates, plus the active choice.
    Previews are served by the reader's page endpoint, using each page's index."""
    comic = _get_comic_for_cover(db, comic_id)
    return _build_cover_options(comic, _get_archive_pages(comic))


@router.put("/{comic_id}/cover", response_model=ComicCoverOptionsResponse, name="set_cover_page")
def set_cover_page(comic_id: int, payload: ComicCoverPageUpdate, db: SessionDep, admin: AdminUser):
    """Use one of the archive's pages, by filename, as the cover."""
    comic = _get_comic_for_cover(db, comic_id)
    pages = _get_archive_pages(comic)
    if payload.filename not in pages:
        raise HTTPException(status_code=400, detail="That page is not in this comic")

    _remove_cover_override_image(comic)
    comic.cover_override_page = payload.filename
    return _regenerate_cover(db, comic, pages)


@router.post("/{comic_id}/cover/upload", response_model=ComicCoverOptionsResponse, name="upload_cover")
def upload_cover(comic_id: int, db: SessionDep, admin: AdminUser, file: UploadFile = File(...)):
    """Use an uploaded JPEG, PNG or WebP image as the cover."""
    comic = _get_comic_for_cover(db, comic_id)
    pages = _get_archive_pages(comic)

    if file.content_type not in COVER_UPLOAD_CONTENT_TYPES:
        raise HTTPException(status_code=400, detail="Cover must be a JPEG, PNG or WebP image")

    content = file.file.read(COVER_UPLOAD_MAX_BYTES + 1)
    if len(content) > COVER_UPLOAD_MAX_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail="File too large. Maximum size is 10MB."
        )

    # Trust the decoded image, not the declared content type
    try:
        with Image.open(BytesIO(content)) as img:
            image_format = img.format
            img.verify()
    except Exception:
        raise HTTPException(status_code=400, detail="File is not a valid image")

    extension = COVER_UPLOAD_EXTENSIONS.get(image_format)
    if not extension:
        raise HTTPException(status_code=400, detail="Cover must be a JPEG, PNG or WebP image")

    _remove_cover_override_image(comic)
    settings.cover_override_dir.mkdir(parents=True, exist_ok=True)
    image_path = settings.cover_override_dir / f"{comic.id}.{extension}"
    image_path.write_bytes(content)

    comic.cover_override_image = str(image_path)
    comic.cover_override_page = None
    return _regenerate_cover(db, comic, pages)


@router.delete("/{comic_id}/cover", response_model=ComicCoverOptionsResponse, name="reset_cover")
def reset_cover(comic_id: int, db: SessionDep, admin: AdminUser):
    """Clear any manual cover and go back to the automatic pick."""
    comic = _get_comic_for_cover(db, comic_id)
    pages = _get_archive_pages(comic)

    _remove_cover_override_image(comic)
    comic.cover_override_page = None
    return _regenerate_cover(db, comic, pages)


@router.get("/{comic_id}/download", name="download")
def download_comic(comic: ComicDep, db: SessionDep, current_user: CurrentUser):
    """Download the original comic file when downloads are allowed for this user."""
    assert_user_can_view_comic(comic, current_user, hide_denied=True)

    if not user_can_download(current_user, db):
        raise HTTPException(status_code=403, detail="Downloads are not allowed for this account")

    if not comic.absolute_path or not Path(comic.absolute_path).is_file():
        raise HTTPException(status_code=404, detail="Comic file not found")

    response = FileResponse(
        path=comic.absolute_path,
        filename=get_opds_download_filename(comic),
        media_type=get_opds_acquisition_type(comic),
    )
    release_db_connection(db)
    return response


@router.get("/random/backgrounds", name="random_backgrounds")
def get_random_backgrounds(
        db: SessionDep,
        current_user: CurrentUser,
        limit: int = 20
):
    """
    Get a list of random comic thumbnail URLs for authenticated users.
    Optimized for performance: Avoids SQL 'ORDER BY RANDOM()' sorting.
    """
    # 1. Fetch ALL eligible IDs (Linear scan, fast)
    # We only fetch the ID column to minimize memory usage
    query = (
        db.query(Comic.id, Comic.updated_at)
        .join(Volume)
        .join(Series)
        .filter(Comic.thumbnail_path != None)
    )

    query = filter_by_user_access(query, current_user)

    age_filter = get_comic_age_restriction(current_user)
    if age_filter is not None:
        query = query.filter(age_filter)

    all_rows = query.all()

    # SQLAlchemy returns a list of tuples like [(1,), (2,), (5,)]
    # We flatten this to a standard list [1, 2, 5]
    #all_ids = [r[0] for r in all_ids_query]

    if not all_rows:
        return []

    # 2. Python Sample (Instant)
    # Safe handling if we have fewer comics than the requested limit
    sample_size = min(len(all_rows), limit)
    selected_rows = random.sample(all_rows, sample_size)

    # 3. Construct URLs (No extra DB query needed)
    return [get_thumbnail_url(cid, updated_at) for cid, updated_at in selected_rows]


@router.get("/covers/manifest", name="cover_manifest")
def get_cover_manifest(
        db: SessionDep,
        current_user: CurrentUser,
        context_type: Literal["series", "volume", "reading_list", "collection", "pull_list"],
        context_id: int,
        offset: Annotated[int, Query(ge=0)] = 0,
        limit: Annotated[int, Query(ge=1, le=120)] = COVER_MANIFEST_PAGE_SIZE,
        anchor_comic_id: Annotated[int | None, Query(ge=1)] = None,
):
    """
    Returns a page of Comic IDs and Titles to power the Cover Browser.
    Handles known reverse-numbering runs like Countdown and Zero Hour.
    """

    # 1. Base Query
    # OPTIMIZED: Uses explicit labels to ensure 'Series Name' and 'Comic Title' don't collide.
    query = db.query(
        Comic.id,
        Comic.title,
        Comic.number,
        Comic.updated_at,
        Volume.volume_number,
        Series.name.label("series_name")
    ) \
        .select_from(Comic) \
        .join(Volume) \
        .join(Series)

    # Apply Security
    query = filter_by_user_access(query, current_user)

    # --- AGE RATING FILTER ---
    # Switch to Series Level check.
    # Prevents leaking covers of "Safe" issues that belong to "Banned" series.
    age_filter = get_series_age_restriction(current_user)
    if age_filter is not None:
        query = query.filter(age_filter)
    # -------------------------


    # --- DEFINE SORT LOGIC (Shared with comic_helpers) ---
    # Push NULL/-1 dates to bottom (9999)
    sort_year = case((or_(Comic.year == None, Comic.year == -1), 9999), else_=Comic.year)
    sort_month = case((or_(Comic.month == None, Comic.month == -1), 99), else_=Comic.month)
    sort_day = case((or_(Comic.day == None, Comic.day == -1), 99), else_=Comic.day)
    # 3. Context Filtering & Sorting
    if context_type == "volume":

        # Check for Gimmick Series Name via simple scalar query first
        # (Optimization: We could join, but explicit check is safer for logic branching)
        series_name = db.query(Series.name).join(Volume).filter(Volume.id == context_id).scalar()

        is_reverse_series = bool(series_name and series_name.lower() in REVERSE_NUMBERING_SERIES)
        format_weight = get_format_sort_index()

        query = query.filter(Comic.volume_id == context_id) \
            .order_by(
                format_weight,
                *get_issue_number_sort_keys(is_reverse_series),
                sort_year.asc(),
                sort_month.asc(),
                sort_day.asc(),
            )

    elif context_type == "series":

        # Check Name
        series_name = db.query(Series.name).filter(Series.id == context_id).scalar()

        is_reverse_series = bool(series_name and series_name.lower() in REVERSE_NUMBERING_SERIES)

        format_weight = get_format_sort_index()
        query = query.filter(Volume.series_id == context_id) \
            .order_by(Volume.volume_number, format_weight,
                      *get_issue_number_sort_keys(is_reverse_series),
                      sort_year.asc(), sort_month.asc(), sort_day.asc())

    elif context_type == "reading_list":
        # Explicit Join: Join ReadingListItem to Comic
        query = query.join(ReadingListItem, ReadingListItem.comic_id == Comic.id) \
            .filter(ReadingListItem.reading_list_id == context_id) \
            .order_by(ReadingListItem.position)

    elif context_type == "pull_list":
        # Explicit Join: Join PullListItem to Comic
        # Pull lists are private, so only the owner can browse one
        query = query.join(PullListItem, PullListItem.comic_id == Comic.id) \
            .join(PullList, PullList.id == PullListItem.pull_list_id) \
            .filter(PullListItem.pull_list_id == context_id, PullList.user_id == current_user.id) \
            .order_by(PullListItem.sort_order)

    elif context_type == "collection":
        # Explicit Join: Join CollectionItem to Comic
        # Fixes "Can't determine which FROM clause" error
        query = query.join(CollectionItem, CollectionItem.comic_id == Comic.id) \
            .filter(CollectionItem.collection_id == context_id) \
            .order_by(Comic.year.asc(), Series.name.asc(), func.cast(Comic.number, Float))

    total = query.order_by(None).count()

    if anchor_comic_id is not None and total:
        ordered_ids = [row[0] for row in query.with_entities(Comic.id).all()]
        try:
            anchor_index = ordered_ids.index(anchor_comic_id)
        except ValueError:
            pass
        else:
            max_offset = max(total - limit, 0)
            offset = min(max(anchor_index - (limit // 2), 0), max_offset)

    items = query.offset(offset).limit(limit).all()

    return {
        "total": total,
        "offset": offset,
        "limit": limit,
        "has_previous": offset > 0,
        "has_more": offset + len(items) < total,
        "items": [
            {
                "comic_id": r.id,
                # Explicitly use the labeled series name
                "label": f"{r.series_name} #{r.number}",
                "thumbnail_url": get_thumbnail_url(r.id, r.updated_at)
            }
            for r in items
        ]
    }
