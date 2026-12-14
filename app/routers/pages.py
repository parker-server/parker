import random
from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from app.core import setting_keys
from app.core.comic_helpers import get_smart_cover, user_can_download
from app.api.deps import SessionDep, ComicDep, VolumeDep, SeriesDep, LibraryDep, CurrentUser
from app.config import settings
from app.core.settings_loader import get_cached_setting
from app.core.templates import templates
from app.core.themes import ACCENTS, THEMES, resolve_appearance
from app.core.utils import get_route_map
from app.models.comic import Comic, Volume
from app.core.login_effects import get_active_effect
from app.core.login_backgrounds import SOLID_COLORS, STATIC_COVERS
from app.services.notifications import NotificationService
from app.services.problem_reports import problem_reports_enabled, user_can_report
from app.services.settings_service import SettingsService
from app.services.startup_diagnostics import (
    build_home_startup_notice,
    build_home_upgrade_hint,
    collect_startup_diagnostics,
)

router = APIRouter()


def _shuffled_login_static_cover_urls(base_url: str) -> list[str]:
    filenames = list(STATIC_COVERS)
    random.shuffle(filenames)
    return [
        f"{base_url}/static/img/login-covers/{filename}"
        for filename in filenames
    ]


# Frontend routes
@router.get("/", response_class=HTMLResponse, name="home")
def home(request: Request, db: SessionDep, user: CurrentUser):
    """Home page - Library browser"""
    is_admin = bool(user.is_superuser)
    startup_notice = None
    upgrade_hint = None

    try:
        diagnostics = collect_startup_diagnostics(
            db,
            database_url=settings.database_url,
            include_security_checks=is_admin,
        )
    except Exception:
        diagnostics = None

    if diagnostics is not None:
        startup_notice = build_home_startup_notice(diagnostics, is_admin=is_admin)
        upgrade_hint = build_home_upgrade_hint(diagnostics, is_admin=is_admin)

    return templates.TemplateResponse(
        request=request,
        name="index.html",
        context={
            "startup_notice": startup_notice,
            "upgrade_hint": upgrade_hint,
            "is_admin": is_admin,
            # Admin API routes are left out of Home's route map, so admins get
            # the scan path here for the setup steps. Readers get none.
            "scan_path": (
                get_route_map(request.app, with_admin_routes=True)["libraries"]["scan"]
                if is_admin else None
            ),
        },
    )


@router.get("/reader/{comic_id}", response_class=HTMLResponse, name="reader")
def reader(request: Request, comic_id: int, db: SessionDep, user: CurrentUser):
    """Comic reader"""
    return templates.TemplateResponse(request=request, name="reader.html", context={
        "comic_id": comic_id,
        "can_report": user_can_report(user, db),
    })

@router.get("/search", response_class=HTMLResponse, name="search")
def search(request: Request, user: CurrentUser):
    """Search page"""
    return templates.TemplateResponse(request=request, name="search.html")


@router.get("/people/{person_id}", response_class=HTMLResponse, name="person_detail")
def person_detail(request: Request, person_id: int, user: CurrentUser):
    """Person detail page"""
    return templates.TemplateResponse(request=request, name="people/detail.html", context={
        "person_id": person_id
    })


@router.get("/insights", response_class=HTMLResponse, name="insights")
def insights(request: Request, user: CurrentUser):
    """Insights landing page"""
    return templates.TemplateResponse(request=request, name="insights.html")


@router.get("/timelines", response_class=HTMLResponse, name="timelines")
def timelines(request: Request, user: CurrentUser):
    """Library timeline page"""
    return templates.TemplateResponse(request=request, name="timelines.html")


@router.get("/insights/creator-chemistry", response_class=HTMLResponse, name="insights_creator_chemistry")
def insights_creator_chemistry(request: Request, user: CurrentUser):
    """Creator collaboration insights page"""
    return templates.TemplateResponse(request=request, name="insights_creator.html")


@router.get("/insights/character-chemistry", response_class=HTMLResponse, name="insights_character_chemistry")
def insights_character_chemistry(request: Request, user: CurrentUser):
    """Character co-appearance insights page"""
    return templates.TemplateResponse(request=request, name="insights_character.html")


@router.get("/insights/writer-character", response_class=HTMLResponse, name="insights_writer_character")
def insights_writer_character(request: Request, user: CurrentUser):
    """Writer to character insights page"""
    return templates.TemplateResponse(request=request, name="insights_writer_character.html")


@router.get("/insights/artist-character", response_class=HTMLResponse, name="insights_artist_character")
def insights_artist_character(request: Request, user: CurrentUser):
    """Artist to character insights page"""
    return templates.TemplateResponse(request=request, name="insights_artist_character.html")

@router.get("/collections", response_class=HTMLResponse, name="collections")
def collections_view(request: Request, user: CurrentUser):
    """Collections page"""
    return templates.TemplateResponse(request=request, name="collections/collections.html")

@router.get("/collections/{collection_id}", response_class=HTMLResponse, name="collection_detail")
def collection_detail(request: Request, collection_id: int, user: CurrentUser):
    return templates.TemplateResponse(request=request, name="collections/collection_detail.html",
                                      context={"collection_id": collection_id})

@router.get("/reading-lists", response_class=HTMLResponse, name="reading_lists")
def reading_lists_view(request: Request, user: CurrentUser):
    """Reading lists page"""
    return templates.TemplateResponse(request=request, name="reading_lists/reading_lists.html")

@router.get("/reading-lists/{reading_list_id}", response_class=HTMLResponse, name="reading_list_detail")
def reading_list_detail(request: Request, reading_list_id: int, user: CurrentUser):
    return templates.TemplateResponse(request=request, name="reading_lists/reading_list_detail.html", context={
        "reading_list_id": reading_list_id
    })

@router.get("/continue-reading", response_class=HTMLResponse, name="continue_reading")
def continue_reading(request: Request, user: CurrentUser):
    """Continue reading page"""
    return templates.TemplateResponse(request=request, name="continue_reading.html")

@router.get("/libraries", response_class=HTMLResponse, name="libraries")
def libraries_page(request: Request):
    return templates.TemplateResponse(request=request, name="libraries/index.html")

@router.get("/libraries/{library_id}", response_class=HTMLResponse, name="library_detail")
def library_view(request: Request, library: LibraryDep, user: CurrentUser):
    """View a specific library"""
    return templates.TemplateResponse(request=request, name="libraries/library.html", context={
        "library_id": library.id
    })


@router.get("/series/recent/{kind}", response_class=HTMLResponse, name="recent_series")
def recent_series_page(
        request: Request,
        user: CurrentUser,
        kind: Literal["added", "updated"],
):
    """Browse the same recently added or updated series shown on the home rails."""
    page_details = {
        "added": {
            "title": "Recently Added Series",
            "description": "Series most recently added to Parker.",
        },
        "updated": {
            "title": "Recently Updated Series",
            "description": "Series with the most recently updated issues.",
        },
    }
    return templates.TemplateResponse(
        request=request,
        name="recent_series.html",
        context={"recent_kind": kind, **page_details[kind]},
    )


@router.get("/series/{series_id}", response_class=HTMLResponse, name="series_detail")
def series_detail(
        request: Request,
        series: SeriesDep,
        db: SessionDep,
        user: CurrentUser,
        show_series: bool = Query(False)
):
    """Series detail page"""
    if not show_series and get_cached_setting(setting_keys.UI_AUTO_REDIRECT_SINGLE_VOLUME_SERIES, False):
        volume_ids = (
            db.query(Volume.id)
            .filter(Volume.series_id == series.id)
            .order_by(Volume.volume_number)
            .limit(2)
            .all()
        )
        if len(volume_ids) == 1:
            return RedirectResponse(
                url=request.url_for("volume_detail", volume_id=volume_ids[0].id),
                status_code=307,
            )

    # Find the "Smart Cover" to use for colors/background
    base_query = db.query(Comic).join(Volume).filter(Volume.series_id == series.id)
    cover_comic = get_smart_cover(base_query, series.name, prefer_volume_order=True)

    return templates.TemplateResponse(request=request, name="comics/series_detail.html", context={
        "series_id": series.id,
        "cover": cover_comic
    })


@router.get("/volumes/{volume_id}", response_class=HTMLResponse, name="volume_detail")
def volume_detail(request: Request, volume: VolumeDep, db: SessionDep, user: CurrentUser):
    """Volume detail view"""

    # Find the "Smart Cover" to use for colors/background
    base_query = db.query(Comic).join(Volume).filter(Volume.id == volume.id)
    cover_comic = get_smart_cover(base_query, volume.series.name)

    return templates.TemplateResponse(request=request, name="comics/volume_detail.html", context={
        "volume_id": volume.id,
        "cover": cover_comic
    })

@router.get("/comics/{comic_id}", response_class=HTMLResponse, name="comic_detail")
def comic_detail(request: Request, comic: ComicDep, db: SessionDep, user: CurrentUser):
    """
    Comic detail page.
    Fetches basic metadata server-side for Open Graph tags and Hero Backgrounds.
    """

    return templates.TemplateResponse(request=request, name="comics/comic_detail.html", context={
        "comic_id": comic.id,
        "comic": comic,
        "can_download": user_can_download(user, db),
        "can_report": user_can_report(user, db),
    })

@router.get("/login", response_class=HTMLResponse, name="login")
def login_page(request: Request, db: SessionDep):

    svc = SettingsService(db)
    login_background_style = svc.get(setting_keys.UI_LOGIN_BACKGROUND_STYLE)
    if login_background_style == "random_covers":
        login_background_style = "cycling_static_covers"

    context = {
        "active_effect": get_active_effect(),
        "login_bg_style": login_background_style,
    }

    # Add specific context based on style
    if login_background_style == "solid_color":
        color_key = svc.get(setting_keys.UI_LOGIN_SOLID_COLOR) or "gotham_night"
        if color_key not in SOLID_COLORS:
            color_key = "gotham_night"  # Handle stale DB values
        color_data = SOLID_COLORS.get(color_key)
        context["login_solid_color"] = color_data["gradient"]

    elif login_background_style == "static_cover":
        cover_filename = svc.get(setting_keys.UI_LOGIN_STATIC_COVER) or "amazing-fantasy-15.webp"
        if cover_filename not in STATIC_COVERS:
            cover_filename = "amazing-fantasy-15.webp"  # Handle stale DB values
        context["login_static_cover"] = cover_filename
        context["login_static_cover_info"] = STATIC_COVERS[cover_filename]

    elif login_background_style == "cycling_static_covers":
        context["login_static_cover_urls"] = _shuffled_login_static_cover_urls(settings.clean_base_url)

    return templates.TemplateResponse(request=request, name="login_full.html", context=context)

@router.get("/stacks", response_class=HTMLResponse, name="stacks")
def stacks_index(request: Request, user: CurrentUser):
    return templates.TemplateResponse(request=request, name="pull_lists/index.html")

@router.get("/stacks/{list_id}", response_class=HTMLResponse, name="stack_detail")
def stack_detail(request: Request, list_id: int, user: CurrentUser):
    # We pass the ID to the template; Alpine handles the data fetching
    return templates.TemplateResponse(request=request, name="pull_lists/detail.html", context={
        "list_id": list_id
    })


@router.get("/cover-murals", response_class=HTMLResponse, name="cover_murals")
def cover_murals_index(request: Request, user: CurrentUser):
    return templates.TemplateResponse(request=request, name="cover_murals/index.html")


@router.get("/cover-murals/{mural_id}", response_class=HTMLResponse, name="cover_mural_detail")
def cover_mural_detail(request: Request, mural_id: int, user: CurrentUser):
    return templates.TemplateResponse(request=request, name="cover_murals/detail.html", context={
        "mural_id": mural_id
    })


@router.get("/pull-lists", name="pull_lists_legacy")
def pull_lists_legacy_redirect(request: Request, user: CurrentUser):
    return RedirectResponse(url=request.url_for("stacks"), status_code=307)


@router.get("/pull-lists/{list_id}", name="pull_list_detail_legacy")
def pull_list_detail_legacy_redirect(request: Request, list_id: int, user: CurrentUser):
    return RedirectResponse(url=request.url_for("stack_detail", list_id=list_id), status_code=307)

@router.get("/user/dashboard", response_class=HTMLResponse, name="user_dashboard")
def dashboard(request: Request, db: SessionDep, user: CurrentUser):
    return templates.TemplateResponse(request=request, name="user/dashboard.html", context={
        "problem_reports_enabled": problem_reports_enabled(db),
    })

@router.get("/user/following", response_class=HTMLResponse, name="user_following")
def following_page(request: Request, user: CurrentUser):
    return templates.TemplateResponse(request=request, name="user/following.html")

@router.get("/user/settings", response_class=HTMLResponse, name="user_settings")
def settings_page(request: Request, db: SessionDep, user: CurrentUser):
    settings_svc = SettingsService(db)
    opds_enabled = bool(settings_svc.get(setting_keys.SERVER_OPDS_ENABLED))
    server_appearance = resolve_appearance(
        None,
        user_themes_enabled=False,
        default_theme=settings_svc.get(setting_keys.UI_DEFAULT_THEME),
        default_accent=settings_svc.get(setting_keys.UI_DEFAULT_ACCENT),
    )
    return templates.TemplateResponse(
        request=request,
        name="user/settings.html",
        context={
            "opds_enabled": opds_enabled,
            "notifications_enabled": NotificationService(db).is_enabled(),
            # A missing setting counts as enabled, like other feature switches.
            "user_themes_enabled": settings_svc.get(setting_keys.FEATURES_USER_THEMES_ENABLED) is not False,
            "themes": THEMES,
            "accents": ACCENTS,
            "default_theme": server_appearance["theme"],
            "default_accent": server_appearance["accent"],
        },
    )

@router.get("/user/notifications", response_class=HTMLResponse, name="user_notifications")
def notifications_page(request: Request, db: SessionDep, user: CurrentUser):
    if not NotificationService(db).is_enabled():
        raise HTTPException(status_code=404, detail="Notifications are turned off")
    return templates.TemplateResponse(request=request, name="user/notifications.html")

@router.get("/user/problems", response_class=HTMLResponse, name="user_problems")
def problem_reports_page(request: Request, db: SessionDep, user: CurrentUser):
    if not problem_reports_enabled(db):
        raise HTTPException(status_code=404, detail="Problem reports are turned off")
    return templates.TemplateResponse(request=request, name="user/problems.html")

@router.get("/whats-new", response_class=HTMLResponse, name="whats_new")
def whats_new_page(request: Request, user: CurrentUser):
    return templates.TemplateResponse(request=request, name="whats_new.html")

@router.get("/user/opds-keys", response_class=HTMLResponse, name="user_opds_keys")
def opds_keys_page(request: Request, db: SessionDep, user: CurrentUser):
    if not SettingsService(db).get(setting_keys.SERVER_OPDS_ENABLED):
        raise HTTPException(status_code=404, detail="OPDS keys not found")
    return templates.TemplateResponse(request=request, name="user/opds_keys.html")

@router.get("/user/change-password", response_class=HTMLResponse, name="force_password_change")
def force_password_change_page(request: Request, user: CurrentUser):
    return templates.TemplateResponse(request=request, name="user/force_password_change.html")

@router.get("/user/year-in-review", response_class=HTMLResponse, name="user_year_in_review")
def year_in_review_page(request: Request, user: CurrentUser):
    return templates.TemplateResponse(request=request, name="user/year_in_review.html")



COVER_BROWSER_CONTEXT_LABELS = {
    "collection": "Collection",
    "pull_list": "Stack",
    "reading_list": "Reading List",
    "series": "Series",
    "volume": "Volume",
}


@router.get("/browse/{context_type}/{context_id}", response_class=HTMLResponse, name="cover_browser")
def cover_browser_page(
        request: Request,
        context_type: str,
        context_id: int,
        user: CurrentUser,
        start_comic_id: int = Query(0, ge=0),
        return_to: str | None = Query(None),
):
    return templates.TemplateResponse(request=request, name="comics/cover_browser.html", context={
        "context_type": context_type,
        "context_id": context_id,
        "start_comic_id": start_comic_id,
        "return_to": return_to,
        "context_label": COVER_BROWSER_CONTEXT_LABELS.get(
            context_type,
            context_type.replace("_", " ").title(),
        ),
    })

@router.get("/404", response_class=HTMLResponse, name="404")
def not_found_page(request: Request):
    return templates.TemplateResponse(request=request, name="status_codes/404.html")

