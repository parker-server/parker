from app.core.security import get_password_hash
from app.models.comic import Volume
from app.models.credits import ComicCredit, Person
from app.models.pull_list import PullList, PullListItem
from app.models.reading_progress import ReadingProgress
from app.models.series import Series
from app.models.tags import Character
from app.models.user import User
from app.schemas.pull_list import PULL_LIST_DESCRIPTION_MAX_LENGTH, PULL_LIST_NAME_MAX_LENGTH
from tests.factories import create_comic, create_library_with_root


def _seed_comics(db, user, prefix="pull"):
    lib = create_library_with_root(db, f"{prefix}-lib", f"/tmp/{prefix}-lib")
    user.accessible_libraries.append(lib)
    root = lib.active_root
    series = Series(name=f"{prefix}-series", library=lib)
    volume = Volume(series=series, volume_number=1)

    db.add_all([series, volume])
    db.flush()

    comics = [
        create_comic(
            db, volume, root, f"{prefix}-1.cbz",
            number="1", title=f"{prefix}-one", filename=f"{prefix}-1.cbz",
        ),
        create_comic(
            db, volume, root, f"{prefix}-2.cbz",
            number="2", title=f"{prefix}-two", filename=f"{prefix}-2.cbz",
        ),
        create_comic(
            db, volume, root, f"{prefix}-3.cbz",
            number="3", title=f"{prefix}-three", filename=f"{prefix}-3.cbz",
        ),
    ]

    db.commit()

    for c in comics:
        db.refresh(c)

    return comics


def test_pull_lists_list_create_and_owner_filter(auth_client, db, normal_user):
    comics = _seed_comics(db, normal_user, "list-count")

    other_user = User(
        username="otherpulluser",
        email="otherpull@example.com",
        hashed_password=get_password_hash("password123"),
        is_superuser=False,
        is_active=True,
    )
    db.add(other_user)
    db.commit()

    mine_b = PullList(user_id=normal_user.id, name="B List")
    mine_a = PullList(user_id=normal_user.id, name="A List")
    not_mine = PullList(user_id=other_user.id, name="Other List")
    db.add_all([mine_b, mine_a, not_mine])
    db.flush()
    db.add_all([
        PullListItem(pull_list_id=mine_a.id, comic_id=comics[0].id, sort_order=0),
        PullListItem(pull_list_id=mine_a.id, comic_id=comics[1].id, sort_order=1),
        PullListItem(pull_list_id=mine_b.id, comic_id=comics[2].id, sort_order=0),
        PullListItem(pull_list_id=not_mine.id, comic_id=comics[0].id, sort_order=0),
    ])
    db.commit()

    response = auth_client.get("/api/pull-lists/")

    assert response.status_code == 200
    payload = response.json()
    names = [item["name"] for item in payload]
    assert names == ["A List", "B List"]
    assert {item["name"]: item["comic_count"] for item in payload} == {
        "A List": 2,
        "B List": 1,
    }

    create = auth_client.post(
        "/api/pull-lists/",
        json={"name": "Created List", "description": "for reading"},
    )

    assert create.status_code == 200
    payload = create.json()
    assert payload["name"] == "Created List"
    assert payload["description"] == "for reading"


def test_pull_lists_list_counts_only_age_visible_items(auth_client, db, normal_user):
    normal_user.max_age_rating = "Teen"
    normal_user.allow_unknown_age_ratings = False

    lib = create_library_with_root(db, "pull-age-lib", "/tmp/pull-age-lib")
    normal_user.accessible_libraries.append(lib)
    root = lib.active_root

    safe_series = Series(name="pull-age-safe", library=lib)
    safe_volume = Volume(series=safe_series, volume_number=1)
    poisoned_series = Series(name="pull-age-poisoned", library=lib)
    poisoned_volume = Volume(series=poisoned_series, volume_number=1)
    db.add_all([safe_series, safe_volume, poisoned_series, poisoned_volume])
    db.flush()

    safe_comic = create_comic(
        db,
        safe_volume,
        root,
        "pull-age-safe.cbz",
        number="1",
        title="Safe Stack Item",
        filename="pull-age-safe.cbz",
        age_rating="Teen",
    )
    poisoned_comic = create_comic(
        db,
        poisoned_volume,
        root,
        "pull-age-poisoned.cbz",
        number="1",
        title="Poisoned Stack Item",
        filename="pull-age-poisoned.cbz",
        age_rating="Teen",
    )
    create_comic(
        db,
        poisoned_volume,
        root,
        "pull-age-mature.cbz",
        number="2",
        title="Mature Stack Sibling",
        filename="pull-age-mature.cbz",
        age_rating="Mature 17+",
    )

    mixed = PullList(user_id=normal_user.id, name="Mixed Stack")
    hidden_only = PullList(user_id=normal_user.id, name="Hidden Stack")
    db.add_all([mixed, hidden_only])
    db.flush()
    db.add_all([
        PullListItem(pull_list_id=mixed.id, comic_id=safe_comic.id, sort_order=0),
        PullListItem(pull_list_id=mixed.id, comic_id=poisoned_comic.id, sort_order=1),
        PullListItem(pull_list_id=hidden_only.id, comic_id=poisoned_comic.id, sort_order=0),
    ])
    db.commit()

    response = auth_client.get("/api/pull-lists/")

    assert response.status_code == 200
    counts = {item["name"]: item["comic_count"] for item in response.json()}
    assert counts["Mixed Stack"] == 1
    assert counts["Hidden Stack"] == 0


def test_pull_list_detail_returns_items_and_metadata(auth_client, db, normal_user):
    comics = _seed_comics(db, normal_user, "detail")

    plist = PullList(user_id=normal_user.id, name="Detail List")
    db.add(plist)
    db.flush()

    db.add_all([
        PullListItem(pull_list_id=plist.id, comic_id=comics[1].id, sort_order=1),
        PullListItem(pull_list_id=plist.id, comic_id=comics[0].id, sort_order=0),
    ])
    db.commit()

    response = auth_client.get(f"/api/pull-lists/{plist.id}")

    assert response.status_code == 200
    payload = response.json()
    assert payload["name"] == "Detail List"
    assert [item["id"] for item in payload["items"]] == [comics[0].id, comics[1].id]
    assert payload["resume_to"] == {"comic_id": comics[0].id, "status": "new"}
    assert payload["details"] == {
        "writers": [],
        "pencillers": [],
        "characters": [],
        "teams": [],
        "locations": [],
    }

    db.add(ReadingProgress(
        user_id=normal_user.id,
        comic_id=comics[0].id,
        current_page=9,
        total_pages=10,
        completed=True,
    ))
    db.commit()

    continued = auth_client.get(f"/api/pull-lists/{plist.id}")

    assert continued.status_code == 200
    assert continued.json()["resume_to"] == {"comic_id": comics[1].id, "status": "continue"}

    missing = auth_client.get("/api/pull-lists/999999")
    assert missing.status_code == 404
    assert missing.json()["detail"] == "Pull list not found"


def test_pull_list_update_and_delete_paths(auth_client, db, normal_user):
    plist = PullList(user_id=normal_user.id, name="Old", description="old desc")
    db.add(plist)
    db.commit()

    update = auth_client.put(
        f"/api/pull-lists/{plist.id}",
        json={"name": "New", "description": "new desc"},
    )

    assert update.status_code == 200
    assert update.json()["name"] == "New"
    assert update.json()["description"] == "new desc"

    update_missing = auth_client.put("/api/pull-lists/999999", json={"name": "x"})
    assert update_missing.status_code == 404

    delete = auth_client.delete(f"/api/pull-lists/{plist.id}")
    assert delete.status_code == 200
    assert delete.json() == {"message": "List deleted"}

    delete_missing = auth_client.delete(f"/api/pull-lists/{plist.id}")
    assert delete_missing.status_code == 404


def test_pull_list_create_and_update_validate_name_and_description(auth_client, db, normal_user):
    create = auth_client.post(
        "/api/pull-lists/",
        json={"name": "  Trimmed Stack  ", "description": "   "},
    )

    assert create.status_code == 200
    payload = create.json()
    assert payload["name"] == "Trimmed Stack"
    assert payload["description"] is None

    plist = db.get(PullList, payload["id"])

    update = auth_client.put(
        f"/api/pull-lists/{plist.id}",
        json={"name": "  Updated Stack  ", "description": "  optional notes  "},
    )

    assert update.status_code == 200
    assert update.json()["name"] == "Updated Stack"
    assert update.json()["description"] == "optional notes"

    clear_description = auth_client.put(
        f"/api/pull-lists/{plist.id}",
        json={"description": "   "},
    )

    assert clear_description.status_code == 200
    assert clear_description.json()["description"] is None

    invalid_payloads = [
        {"name": "   "},
        {"name": "x" * (PULL_LIST_NAME_MAX_LENGTH + 1)},
        {"name": "Valid", "description": "x" * (PULL_LIST_DESCRIPTION_MAX_LENGTH + 1)},
    ]

    for payload in invalid_payloads:
        assert auth_client.post("/api/pull-lists/", json=payload).status_code == 422
        assert auth_client.put(f"/api/pull-lists/{plist.id}", json=payload).status_code == 422


def test_pull_list_add_item_paths(auth_client, db, normal_user):
    comics = _seed_comics(db, normal_user, "add-item")
    plist = PullList(user_id=normal_user.id, name="Add Item")
    db.add(plist)
    db.commit()

    first = auth_client.post(f"/api/pull-lists/{plist.id}/items", json={"comic_id": comics[0].id})
    second = auth_client.post(f"/api/pull-lists/{plist.id}/items", json={"comic_id": comics[1].id})

    assert first.status_code == 200
    assert first.json()["sort_order"] == 0
    assert second.status_code == 200
    assert second.json()["sort_order"] == 1

    duplicate = auth_client.post(f"/api/pull-lists/{plist.id}/items", json={"comic_id": comics[0].id})
    assert duplicate.status_code == 400
    assert duplicate.json()["detail"] == "Comic already in this list"

    comic_missing = auth_client.post(f"/api/pull-lists/{plist.id}/items", json={"comic_id": 999999})
    assert comic_missing.status_code == 404
    assert comic_missing.json()["detail"] == "Comic not found"

    list_missing = auth_client.post("/api/pull-lists/999999/items", json={"comic_id": comics[2].id})
    assert list_missing.status_code == 404
    assert list_missing.json()["detail"] == "Pull list not found"


def test_pull_list_remove_item_paths(auth_client, db, normal_user):
    comics = _seed_comics(db, normal_user, "remove-item")
    plist = PullList(user_id=normal_user.id, name="Remove Item")
    db.add(plist)
    db.flush()
    db.add(PullListItem(pull_list_id=plist.id, comic_id=comics[0].id, sort_order=0))
    db.commit()

    removed = auth_client.delete(f"/api/pull-lists/{plist.id}/items/{comics[0].id}")
    assert removed.status_code == 200
    assert removed.json() == {"message": "Item removed"}

    missing_item = auth_client.delete(f"/api/pull-lists/{plist.id}/items/{comics[1].id}")
    assert missing_item.status_code == 404
    assert missing_item.json()["detail"] == "Item not found in list"

    missing_list = auth_client.delete(f"/api/pull-lists/999999/items/{comics[1].id}")
    assert missing_list.status_code == 404
    assert missing_list.json()["detail"] == "Pull list not found"


def test_pull_list_reorder_paths(auth_client, db, normal_user):
    comics = _seed_comics(db, normal_user, "reorder")
    plist = PullList(user_id=normal_user.id, name="Reorder")
    db.add(plist)
    db.flush()
    db.add_all([
        PullListItem(pull_list_id=plist.id, comic_id=comics[0].id, sort_order=0),
        PullListItem(pull_list_id=plist.id, comic_id=comics[1].id, sort_order=1),
        PullListItem(pull_list_id=plist.id, comic_id=comics[2].id, sort_order=2),
    ])
    db.commit()

    reordered = auth_client.post(
        f"/api/pull-lists/{plist.id}/reorder",
        json={"comic_ids": [comics[2].id, comics[0].id, comics[1].id]},
    )

    assert reordered.status_code == 200
    assert reordered.json()["resume_to"] == {"comic_id": comics[2].id, "status": "new"}

    items = db.query(PullListItem).filter(PullListItem.pull_list_id == plist.id).all()
    order_map = {i.comic_id: i.sort_order for i in items}
    assert order_map[comics[2].id] == 0
    assert order_map[comics[0].id] == 1
    assert order_map[comics[1].id] == 2

    missing_list = auth_client.post("/api/pull-lists/999999/reorder", json={"comic_ids": []})
    assert missing_list.status_code == 404
    assert missing_list.json()["detail"] == "Pull list not found"


def test_pull_list_batch_add_paths(auth_client, db, normal_user):
    comics = _seed_comics(db, normal_user, "batch")
    plist = PullList(user_id=normal_user.id, name="Batch")
    db.add(plist)
    db.flush()
    db.add(PullListItem(pull_list_id=plist.id, comic_id=comics[0].id, sort_order=0))
    db.commit()

    empty = auth_client.post(f"/api/pull-lists/{plist.id}/items/batch", json={"comic_ids": []})
    assert empty.status_code == 200
    assert empty.json() == {"message": "No comics selected"}

    all_existing = auth_client.post(
        f"/api/pull-lists/{plist.id}/items/batch",
        json={"comic_ids": [comics[0].id]},
    )
    assert all_existing.status_code == 200
    assert all_existing.json() == {"message": "All selected comics are already in this list"}

    added = auth_client.post(
        f"/api/pull-lists/{plist.id}/items/batch",
        json={"comic_ids": [comics[0].id, comics[1].id, comics[2].id]},
    )
    assert added.status_code == 200
    assert added.json() == {"message": "Added 2 comics to list"}

    items = db.query(PullListItem).filter(PullListItem.pull_list_id == plist.id).order_by(PullListItem.sort_order).all()
    assert [i.comic_id for i in items] == [comics[0].id, comics[1].id, comics[2].id]
    assert [i.sort_order for i in items] == [0, 1, 2]

    missing_list = auth_client.post("/api/pull-lists/999999/items/batch", json={"comic_ids": [comics[2].id]})
    assert missing_list.status_code == 404
    assert missing_list.json()["detail"] == "Pull list not found"


def _seed_restricted_comics(db, user):
    """
    Seed one comic the user can see, one in a library they can't access, and one
    above their age rating. Each has its own writer and character.
    """
    user.max_age_rating = "Teen"
    user.allow_unknown_age_ratings = False

    open_lib = create_library_with_root(db, "stack-open-lib", "/tmp/stack-open-lib")
    hidden_lib = create_library_with_root(db, "stack-hidden-lib", "/tmp/stack-hidden-lib")
    user.accessible_libraries.append(open_lib)

    comics = {}
    for key, lib, age_rating in (
        ("open", open_lib, "Teen"),
        ("hidden", hidden_lib, "Teen"),
        ("mature", open_lib, "Mature 17+"),
    ):
        series = Series(name=f"{key}-series", library=lib)
        volume = Volume(series=series, volume_number=1)
        writer = Person(name=f"{key}-writer")
        db.add_all([series, volume, writer])
        db.flush()
        comic = create_comic(
            db, volume, lib.active_root, f"{key}.cbz",
            number="1", title=f"{key}-title", filename=f"{key}.cbz", age_rating=age_rating,
        )
        comic.characters.append(Character(name=f"{key}-character"))
        db.add(ComicCredit(comic_id=comic.id, person_id=writer.id, role="writer"))
        comics[key] = comic

    plist = PullList(user_id=user.id, name="Scoped Stack")
    db.add(plist)
    db.commit()

    return plist, comics


def test_pull_list_add_rejects_comics_the_user_cannot_see(auth_client, db, normal_user):
    plist, comics = _seed_restricted_comics(db, normal_user)
    url = f"/api/pull-lists/{plist.id}/items"

    hidden = auth_client.post(url, json={"comic_id": comics["hidden"].id})
    missing = auth_client.post(url, json={"comic_id": 999999})
    mature = auth_client.post(url, json={"comic_id": comics["mature"].id})

    # A hidden comic must look exactly like one that doesn't exist
    assert hidden.status_code == missing.status_code == 404
    assert hidden.json() == missing.json()
    assert mature.status_code == 403
    assert db.query(PullListItem).filter(PullListItem.pull_list_id == plist.id).count() == 0


def test_pull_list_add_rejects_safe_comic_in_age_restricted_series(auth_client, db, normal_user):
    plist, comics = _seed_restricted_comics(db, normal_user)
    mature = comics["mature"]
    safe_sibling = create_comic(
        db, mature.volume, mature.volume.series.library.active_root, "safe-sibling.cbz",
        number="2", title="safe-sibling", filename="safe-sibling.cbz", age_rating="Teen",
    )
    db.commit()

    response = auth_client.post(f"/api/pull-lists/{plist.id}/items", json={"comic_id": safe_sibling.id})

    assert response.status_code == 403


def test_pull_list_batch_add_skips_comics_the_user_cannot_see(auth_client, db, normal_user):
    plist, comics = _seed_restricted_comics(db, normal_user)
    url = f"/api/pull-lists/{plist.id}/items/batch"

    none_visible = auth_client.post(
        url, json={"comic_ids": [comics["hidden"].id, comics["mature"].id, 999999]},
    )
    assert none_visible.status_code == 200
    assert none_visible.json() == {"message": "None of the selected comics are available"}

    mixed = auth_client.post(
        url, json={"comic_ids": [comics["hidden"].id, comics["open"].id, comics["open"].id, comics["mature"].id]},
    )
    assert mixed.status_code == 200
    assert mixed.json() == {"message": "Added 1 comics to list"}

    items = db.query(PullListItem).filter(PullListItem.pull_list_id == plist.id).all()
    assert [item.comic_id for item in items] == [comics["open"].id]


def test_pull_list_hides_existing_items_the_user_cannot_see(auth_client, db, normal_user):
    """Items added before the checks existed, or before access was taken away, stay hidden."""
    plist, comics = _seed_restricted_comics(db, normal_user)
    db.add_all([
        PullListItem(pull_list_id=plist.id, comic_id=comics["hidden"].id, sort_order=0),
        PullListItem(pull_list_id=plist.id, comic_id=comics["mature"].id, sort_order=1),
        PullListItem(pull_list_id=plist.id, comic_id=comics["open"].id, sort_order=2),
    ])
    db.commit()

    listing = auth_client.get("/api/pull-lists/")
    assert [item["comic_count"] for item in listing.json()] == [1]

    detail = auth_client.get(f"/api/pull-lists/{plist.id}").json()
    assert [item["id"] for item in detail["items"]] == [comics["open"].id]
    assert detail["resume_to"]["comic_id"] == comics["open"].id
    assert detail["details"]["writers"] == ["open-writer"]
    assert detail["details"]["characters"] == ["open-character"]

    reordered = auth_client.post(
        f"/api/pull-lists/{plist.id}/reorder",
        json={"comic_ids": [comics["hidden"].id, comics["mature"].id, comics["open"].id]},
    )
    assert reordered.json()["resume_to"]["comic_id"] == comics["open"].id


def test_pull_list_admin_can_add_from_any_library(admin_client, db, admin_user, normal_user):
    _, comics = _seed_restricted_comics(db, normal_user)
    plist = PullList(user_id=admin_user.id, name="Admin Stack")
    db.add(plist)
    db.commit()

    added = admin_client.post(f"/api/pull-lists/{plist.id}/items", json={"comic_id": comics["hidden"].id})
    batch = admin_client.post(
        f"/api/pull-lists/{plist.id}/items/batch",
        json={"comic_ids": [comics["mature"].id, comics["open"].id]},
    )
    detail = admin_client.get(f"/api/pull-lists/{plist.id}").json()

    assert added.status_code == 200
    assert batch.json() == {"message": "Added 2 comics to list"}
    assert len(detail["items"]) == 3
    assert detail["details"]["writers"] == ["hidden-writer", "mature-writer", "open-writer"]
