from fastapi import APIRouter, HTTPException
from sqlalchemy.orm import joinedload, aliased
from sqlalchemy import func, select

from app.core.comic_helpers import (assert_user_can_view_comic, filter_series_query_to_user,
                                    get_aggregated_metadata, get_thumbnail_url,
                                    get_container_resume_target)
from app.api.deps import SessionDep, CurrentUser
from app.models.pull_list import PullList, PullListItem
from app.models.comic import Comic
from app.models.series import Series
from app.models.comic import Volume
from app.models.tags import Character, Team, Location
from app.models.credits import Person


from app.schemas.pull_list import (
    AddComicRequest,
    BatchAddComicRequest,
    PullListAddItemResponse,
    PullListComic,
    PullListCreate,
    PullListDetailResponse,
    PullListListItem,
    PullListMessageResponse,
    PullListMetadataDetails,
    PullListReorderResponse,
    PullListResponse,
    PullListUpdate,
    ReorderRequest,
)
from app.schemas.comic import ReaderResumeTarget

router = APIRouter()


def _serialize_pull_list(plist: PullList) -> PullListResponse:
    return PullListResponse(
        id=plist.id,
        name=plist.name,
        description=plist.description,
        created_at=plist.created_at,
        updated_at=plist.updated_at,
    )


def get_visible_item_count(user):
    """Subquery counting the items of each PullList row that the user can see."""
    item_alias = aliased(PullListItem)
    count_stmt = (
        select(func.count(item_alias.id))
        .join(Comic, item_alias.comic_id == Comic.id)
        .join(Volume, Comic.volume_id == Volume.id)
        .join(Series, Volume.series_id == Series.id)
        .where(item_alias.pull_list_id == PullList.id)
    )

    return filter_series_query_to_user(count_stmt, user).scalar_subquery()


def _get_visible_comic_ids(db: SessionDep, user: CurrentUser, comic_ids: list[int]) -> set[int]:
    """Return which of these comics would show up in the user's own lists."""
    query = db.query(Comic.id).join(Volume).join(Series).filter(Comic.id.in_(comic_ids))
    return {row[0] for row in filter_series_query_to_user(query, user).all()}


@router.get("/", response_model=list[PullListListItem], name="list")
def get_my_lists(db: SessionDep, current_user: CurrentUser):
    """List all pull lists for the current user."""

    # Don't hide the list just because of one bad apple.
    # We return all lists, and filter the items inside the detail view.
    results = (
        db.query(PullList, get_visible_item_count(current_user).label("comic_count"))
        .filter(PullList.user_id == current_user.id)
        .order_by(PullList.name)
        .all()
    )

    return [
        PullListListItem(
            id=plist.id,
            name=plist.name,
            description=plist.description,
            comic_count=int(comic_count or 0),
            created_at=plist.created_at,
            updated_at=plist.updated_at,
        )
        for plist, comic_count in results
    ]


@router.post("/", response_model=PullListResponse, name="create")
def create_list(list_data: PullListCreate, db: SessionDep, current_user: CurrentUser):
    """Create a new pull list."""
    new_list = PullList(
        user_id=current_user.id,
        name=list_data.name,
        description=list_data.description
    )
    db.add(new_list)
    db.commit()
    db.refresh(new_list)
    return _serialize_pull_list(new_list)


@router.get("/{list_id}", response_model=PullListDetailResponse, name="detail")
def get_list_details(list_id: int, db: SessionDep, current_user: CurrentUser):
    """
    Get list details + items sorted by user preference.
    OPTIMIZED: Uses joinedload to prevent N+1 queries on items loop.
    SECURED: Filters out banned items instead of blocking the whole list.
    """

    # 1. Fetch List Metadata (No items joined yet)
    plist = db.query(PullList).filter(
        PullList.id == list_id,
        PullList.user_id == current_user.id
    ).first()

    if not plist:
        raise HTTPException(status_code=404, detail="Pull list not found")

    # 2. Fetch Items (Secure Item Filter)
    # We query PullListItem directly. This allows us to:
    # A. Join Comic/Series to check Library access and Age Ratings
    # B. Filter OUT the banned items via SQL
    # C. Sort via SQL (Efficient)
    query = db.query(PullListItem).join(Comic).join(Volume).join(Series) \
        .options(joinedload(PullListItem.comic).joinedload(Comic.volume).joinedload(Volume.series)) \
        .filter(PullListItem.pull_list_id == list_id)

    # This hides:
    # 1. Comics in libraries the user can't access
    # 2. Explicit Comics
    # 3. "Safe" Comics that belong to an Explicit Series
    query = filter_series_query_to_user(query, current_user)

    items = query.order_by(PullListItem.sort_order).all()

    # 2. Build formatted item list (In-Memory, efficient now)
    items_data = []

    for item in items:
        if not item.comic: continue

        items_data.append(
            PullListComic(
                id=item.comic.id,
                item_id=item.id,
                title=item.comic.title,
                # These accesses are now safe/cached
                series_name=item.comic.volume.series.name,
                volume_number=item.comic.volume.volume_number,
                number=item.comic.number,
                thumbnail_path=get_thumbnail_url(item.comic.id, item.comic.updated_at),
                sort_order=item.sort_order,
                read=False,  # we could join ReadingProgress here in the future
            )
        )

    resume_comic_id, resume_status = get_container_resume_target(
        db,
        user_id=current_user.id,
        ordered_comic_ids=[item.id for item in items_data],
    )

    # 3. Aggregated Metadata (5 queries, acceptable for detail view)
    details = PullListMetadataDetails(
        writers=get_aggregated_metadata(db, Person, PullListItem, PullListItem.pull_list_id, list_id,
                                        'writer', user=current_user),
        pencillers=get_aggregated_metadata(db, Person, PullListItem, PullListItem.pull_list_id, list_id,
                                           'penciller', user=current_user),
        characters=get_aggregated_metadata(db, Character, PullListItem, PullListItem.pull_list_id, list_id,
                                           user=current_user),
        teams=get_aggregated_metadata(db, Team, PullListItem, PullListItem.pull_list_id, list_id,
                                      user=current_user),
        locations=get_aggregated_metadata(db, Location, PullListItem, PullListItem.pull_list_id, list_id,
                                          user=current_user),
    )

    return PullListDetailResponse(
        id=plist.id,
        name=plist.name,
        description=plist.description,
        created_at=plist.created_at,
        items=items_data,
        details=details,
        resume_to=ReaderResumeTarget(comic_id=resume_comic_id, status=resume_status),
    )


@router.put("/{list_id}", response_model=PullListResponse, name="update")
def update_list(list_id: int, update_data: PullListUpdate, db: SessionDep, current_user: CurrentUser):
    """Rename or update description."""
    plist = db.query(PullList).filter(PullList.id == list_id, PullList.user_id == current_user.id).first()
    if not plist:
        raise HTTPException(status_code=404, detail="Pull list not found")

    updated_fields = update_data.model_fields_set

    if "name" in updated_fields and update_data.name is not None:
        plist.name = update_data.name
    if "description" in updated_fields:
        plist.description = update_data.description

    db.commit()
    db.refresh(plist)
    return _serialize_pull_list(plist)


@router.delete("/{list_id}", response_model=PullListMessageResponse, name="delete")
def delete_list(list_id: int, db: SessionDep, current_user: CurrentUser):
    """Delete the entire list (does not delete comics)."""
    plist = db.query(PullList).filter(PullList.id == list_id, PullList.user_id == current_user.id).first()
    if not plist:
        raise HTTPException(status_code=404, detail="Pull list not found")

    db.delete(plist)
    db.commit()
    return {"message": "List deleted"}


# --- Item Management ---

@router.post("/{list_id}/items", response_model=PullListAddItemResponse, name="add_item")
def add_item_to_list(list_id: int, item_data: AddComicRequest, db: SessionDep, current_user: CurrentUser):
    plist = db.query(PullList).filter(PullList.id == list_id, PullList.user_id == current_user.id).first()
    if not plist: raise HTTPException(status_code=404, detail="Pull list not found")

    comic = db.get(Comic, item_data.comic_id)
    if not comic: raise HTTPException(status_code=404, detail="Comic not found")

    assert_user_can_view_comic(comic, current_user)
    if not _get_visible_comic_ids(db, current_user, [comic.id]):
        raise HTTPException(status_code=403, detail="Content restricted by age rating")

    existing = db.query(PullListItem).filter(PullListItem.pull_list_id == list_id,
                                             PullListItem.comic_id == item_data.comic_id).first()
    if existing: raise HTTPException(status_code=400, detail="Comic already in this list")

    max_order = db.query(func.max(PullListItem.sort_order)).filter(PullListItem.pull_list_id == list_id).scalar()
    new_order = (max_order if max_order is not None else -1) + 1

    new_item = PullListItem(pull_list_id=list_id, comic_id=item_data.comic_id, sort_order=new_order)
    db.add(new_item)
    db.commit()

    return {"message": "Comic added", "sort_order": new_order}


@router.delete("/{list_id}/items/{comic_id}", response_model=PullListMessageResponse, name="remove_item")
def remove_item_from_list(list_id: int, comic_id: int, db: SessionDep, current_user: CurrentUser):
    plist = db.query(PullList).filter(PullList.id == list_id, PullList.user_id == current_user.id).first()
    if not plist: raise HTTPException(status_code=404, detail="Pull list not found")

    item = db.query(PullListItem).filter(PullListItem.pull_list_id == list_id,
                                         PullListItem.comic_id == comic_id).first()
    if not item: raise HTTPException(status_code=404, detail="Item not found in list")

    db.delete(item)
    db.commit()
    return {"message": "Item removed"}


@router.post("/{list_id}/reorder", response_model=PullListReorderResponse, name="reorder_list_items")
def reorder_list_items(list_id: int, order_data: ReorderRequest, db: SessionDep, current_user: CurrentUser):
    plist = db.query(PullList).filter(PullList.id == list_id, PullList.user_id == current_user.id).first()
    if not plist: raise HTTPException(status_code=404, detail="Pull list not found")

    items = db.query(PullListItem).filter(PullListItem.pull_list_id == list_id).all()
    item_map = {item.comic_id: item for item in items}

    for index, comic_id in enumerate(order_data.comic_ids):
        if comic_id in item_map:
            item_map[comic_id].sort_order = index

    db.flush()

    visible_items_query = (
        db.query(PullListItem.comic_id)
        .join(Comic)
        .join(Volume)
        .join(Series)
        .filter(PullListItem.pull_list_id == list_id)
    )
    visible_items_query = filter_series_query_to_user(visible_items_query, current_user)

    ordered_comic_ids = [
        row[0]
        for row in visible_items_query.order_by(PullListItem.sort_order).all()
    ]
    resume_comic_id, resume_status = get_container_resume_target(
        db,
        user_id=current_user.id,
        ordered_comic_ids=ordered_comic_ids,
    )

    db.commit()
    return {
        "message": "List reordered successfully",
        "resume_to": {"comic_id": resume_comic_id, "status": resume_status},
    }


@router.post("/{list_id}/items/batch", response_model=PullListMessageResponse, name="batch_add_items")
def batch_add_items_to_list(list_id: int, batch_data: BatchAddComicRequest, db: SessionDep, current_user: CurrentUser):
    plist = db.query(PullList).filter(PullList.id == list_id, PullList.user_id == current_user.id).first()
    if not plist: raise HTTPException(status_code=404, detail="Pull list not found")

    if not batch_data.comic_ids: return {"message": "No comics selected"}

    # Skip comics the user can't see, without saying whether they exist
    visible_ids = _get_visible_comic_ids(db, current_user, batch_data.comic_ids)
    comic_ids = [cid for cid in dict.fromkeys(batch_data.comic_ids) if cid in visible_ids]
    if not comic_ids: return {"message": "None of the selected comics are available"}

    existing_ids = db.query(PullListItem.comic_id).filter(
        PullListItem.pull_list_id == list_id,
        PullListItem.comic_id.in_(comic_ids)
    ).all()
    existing_set = {r[0] for r in existing_ids}

    new_ids = [cid for cid in comic_ids if cid not in existing_set]
    if not new_ids: return {"message": "All selected comics are already in this list"}

    max_order = db.query(func.max(PullListItem.sort_order)).filter(PullListItem.pull_list_id == list_id).scalar()
    current_order = (max_order if max_order is not None else -1) + 1

    new_items = []
    for cid in new_ids:
        new_items.append(PullListItem(pull_list_id=list_id, comic_id=cid, sort_order=current_order))
        current_order += 1

    db.add_all(new_items)
    db.commit()

    return {"message": f"Added {len(new_items)} comics to list"}

