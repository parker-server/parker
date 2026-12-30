from sqlalchemy.orm import Session
import multiprocessing
from app.core import setting_keys
from app.models.setting import SystemSetting
from typing import Any, List, Dict, Optional

from app.api.deps import SessionDep
from app.core.settings_loader import invalidate_settings_cache
from app.core.login_backgrounds import SOLID_COLORS, STATIC_COVERS
from app.core.themes import ACCENTS, DEFAULT_ACCENT, DEFAULT_THEME, THEMES

SERVER_DISPLAY_NAME_MAX_LENGTH = 32
SCANNING_BATCH_WINDOW_MIN_SECONDS = 60
SETTING_RUNTIME_METADATA_FIELDS = ("min_value", "display_group")


class SettingValidationError(ValueError):
    """Raised when a setting value is syntactically invalid."""


def generate_worker_options():
    """Generate CPU worker options based on available cores"""
    try:
        cpu_count = multiprocessing.cpu_count()
    except Exception:
        cpu_count = 1

    # Option 1: Auto
    options = [
        {"label": "Auto (Safe - 50% Load)", "value": "0"}
    ]

    # Option 2: Explicit counts (1 up to Max)
    for i in range(1, cpu_count + 1):
        label = f"{i} Worker{'s' if i > 1 else ''}"
        if i == cpu_count:
            label += " (Max Performance)"

        options.append({"label": label, "value": str(i)})

    return options

def generate_color_options():
    """Generate color options from SOLID_COLORS dictionary"""

    return [
        {
            "label": data["name"],
            "value": key,
            "group": data.get("group"),
            "gradient": data["gradient"],
        }
        for key, data in SOLID_COLORS.items()
    ]

def generate_cover_options():
    """Generate cover options from STATIC_COVERS dictionary"""

    return sorted([
        {"label": data["name"], "value": filename}
        for filename, data in STATIC_COVERS.items()
    ], key=lambda option: option["label"].casefold())

class SettingsService:
    def __init__(self, db: SessionDep):
        self.db = db

    # --- DEFINITIONS ---
    # Define defaults here. The app will ensure these exist on startup.
    DEFAULTS = [
        {
            "key": setting_keys.GENERAL_APP_NAME, "value": "Parker",
            "description": f"Display name shown on the login and About pages. Top navigation always uses Parker branding. Max {SERVER_DISPLAY_NAME_MAX_LENGTH} characters.",
            "category": "general", "data_type": "string",
            "label": "Server Display Name"
        },
        {
            "key": setting_keys.SCANNING_BATCH_WINDOW, "value": "600",
            "category": "scanning", "data_type": "int",
            "label": "Scan Batch Window (Sec)",
            "description": f"Time to wait for file operations to settle. Minimum {SCANNING_BATCH_WINDOW_MIN_SECONDS} seconds.",
            "min_value": SCANNING_BATCH_WINDOW_MIN_SECONDS,
            "validation_label": "Scan batch window",
            "unit_label": "seconds",
        },
        {
            "key": setting_keys.UI_LOGIN_BACKGROUND_STYLE, "value": "cycling_static_covers",
            "category": "appearance", "data_type": "select",
            "label": "Login Background Style",
            "description": "Choose what appears behind the login form.",
            "display_group": "Login Page",
            "options": [
                {"label": "None (Gradient only)", "value": "none"},
                {"label": "Solid Color", "value": "solid_color"},
                {"label": "Static Cover", "value": "static_cover"},
                {"label": "Cycle Static Covers", "value": "cycling_static_covers"},
            ]
        },
        {
            "key": setting_keys.UI_LOGIN_SOLID_COLOR,
            "value": "superman_classic",
            "category": "appearance",
            "data_type": "select",
            "label": "Login Solid Color",
            "description": "Choose a color gradient.",
            "display_group": "Login Page",
            "depends_on": { "key": setting_keys.UI_LOGIN_BACKGROUND_STYLE, "value": "solid_color" },
            "options": generate_color_options()
        },
        {
            "key": setting_keys.UI_LOGIN_STATIC_COVER,
            "value": "amazing-fantasy-15.webp",
            "category": "appearance",
            "data_type": "select",
            "label": "Login Static Cover",
            "description": "Choose an iconic comic cover.",
            "display_group": "Login Page",
            "depends_on": { "key": setting_keys.UI_LOGIN_BACKGROUND_STYLE, "value": "static_cover" },
            "options": generate_cover_options()
        },

        {
            "key": setting_keys.UI_BACKGROUND_STYLE, "value": "NONE",
            "category": "appearance", "data_type": "select",
            "label": "Background Style",
            "display_group": "Library Presentation",
            "options": [
                {"label": "No background style", "value": "NONE"},
                {"label": "Hero backdrop style", "value": "HERO"},
                {"label": "Colorscape style (Plex)", "value": "COLORSCAPE"},
                {"label": "Colorscape with Hero overlay", "value": "HYBRID"},
            ]
        },
        {
            "key": setting_keys.UI_DEFAULT_THEME, "value": DEFAULT_THEME,
            "category": "appearance", "data_type": "select",
            "label": "Default Theme",
            "description": "The site colors for readers who haven't picked their own theme, and for everyone when user themes are turned off.",
            "display_group": "Site Theme",
            "options": [{"label": label, "value": value} for value, label in THEMES.items()],
        },
        {
            "key": setting_keys.UI_DEFAULT_ACCENT, "value": DEFAULT_ACCENT,
            "category": "appearance", "data_type": "select",
            "label": "Default Accent Color",
            "description": "The color of buttons, links and highlights for readers who haven't picked their own.",
            "display_group": "Site Theme",
            "options": [{"label": label, "value": value} for value, label in ACCENTS.items()],
        },
        {
            "key": setting_keys.UI_PAGINATION_MODE,
            "value": "infinite",
            "category": "appearance",
            "data_type": "select",
            "label": "Pagination Style",
            "description": "How lists of series / issues are loaded.",
            "display_group": "Browsing Behavior",
            "options": [
                {"label": "Infinite Scroll (Load on scroll)", "value": "infinite"},
                {"label": "Classic (Page numbers)", "value": "classic"}
            ]
        },
        {
            "key": setting_keys.UI_SERIES_ISSUE_VOLUME_DIVIDERS,
            "value": "true",
            "category": "appearance",
            "data_type": "bool",
            "label": "Show Series Issue Volume Dividers",
            "description": "Show a vertical divider before the first issue of each new volume in the Series Issues tab.",
            "display_group": "Browsing Behavior",
        },
        {
            "key": setting_keys.UI_AUTO_REDIRECT_SINGLE_VOLUME_SERIES,
            "value": "false",
            "category": "appearance",
            "data_type": "bool",
            "label": "Open Single-Volume Series as Volume",
            "description": "When enabled, opening a series with exactly one volume sends readers directly to that volume page.",
            "display_group": "Browsing Behavior",
        },
        {
            "key": setting_keys.UI_ON_DECK_STALENESS_WEEKS, "value": "4",
            "category": "appearance", "data_type": "int",
            "label": "On Deck Staleness (Weeks)",
            "description": "Hide 'Continue Reading' items if not touched for this many weeks. Set to 0 to disable.",
            "display_group": "Browsing Behavior",
        },
        {
            "key": setting_keys.SYSTEM_TASK_BACKUP_INTERVAL,
            "value": "weekly",
            "category": "system",
            "data_type": "select",
            "label": "Auto-Backup Interval",
            "description": "How often to perform a full database backup.",
            "display_group": "Scheduled Tasks",
            "options": [
                {"label": "Daily", "value": "daily"},
                {"label": "Weekly", "value": "weekly"},
                {"label": "Monthly", "value": "monthly"},
                {"label": "Disabled", "value": "disabled"}
            ]
        },
        {
            "key": setting_keys.SYSTEM_TASK_CLEANUP_INTERVAL,
            "value": "monthly",
            "category": "system",
            "data_type": "select",
            "label": "Auto-Cleanup Interval",
            "description": "How often to clear orphaned metadata (unused characters, tags, etc).",
            "display_group": "Scheduled Tasks",
            "options": [
                {"label": "Daily", "value": "daily"},
                {"label": "Weekly", "value": "weekly"},
                {"label": "Monthly", "value": "monthly"}
            ]
        },
        {
            "key": setting_keys.SYSTEM_TASK_SCAN_INTERVAL,
            "value": "daily",
            "category": "system",
            "data_type": "select",
            "label": "Scheduled Library Scan",
            "description": "Safety net scan for all libraries (useful if folder watching is unreliable).",
            "display_group": "Scheduled Tasks",
            "options": [
                {"label": "Daily", "value": "daily"},
                {"label": "Weekly", "value": "weekly"},
                {"label": "Disabled", "value": "disabled"}
            ]
        },
        {
            "key": setting_keys.JOBS_RETENTION_DAYS,
            "value": "30",
            "category": "system",
            "data_type": "int",
            "label": "Job History Retention (Days)",
            "description": "Delete completed and failed job history older than this many days during global cleanup.",
            "display_group": "Scheduled Tasks",
            "min_value": 1,
            "validation_label": "Job history retention",
            "unit_label": "day",
        },
        {
            "key": setting_keys.NOTIFICATIONS_RETENTION_DAYS,
            "value": "30",
            "category": "system",
            "data_type": "int",
            "label": "Read Notification Retention (Days)",
            "description": "Delete read notifications older than this many days. Unread notifications are kept for 90 days.",
            "display_group": "Scheduled Tasks",
            "min_value": 1,
            "validation_label": "Read notification retention",
            "unit_label": "day",
        },
        {
            "key": setting_keys.SYSTEM_PARALLEL_METADATA_PROCESSING,
            "value": "false",
            "category": "system",
            "data_type": "bool",
            "label": "Enable Parallel Metadata Processing",
            "description": "Use multiple CPU cores to speed up comic metadata extraction / parsing. May increase system load.",
            "display_group": "Metadata Processing",
        },
        {
            "key": setting_keys.SYSTEM_PARALLEL_METADATA_WORKERS,
            "value": "0",
            "category": "system",
            "data_type": "select",
            "label": "Parallel Metadata Worker Count",
            "description": "Control how many CPU cores are used for comic metadata extraction / parsing.",
            "display_group": "Metadata Processing",
            "options": generate_worker_options()
        },
        {
            "key": setting_keys.SYSTEM_PARALLEL_METADATA_WRITER_SUMMARY_TIMEOUT_SECONDS,
            "value": "180",
            "category": "system",
            "data_type": "int",
            "label": "Metadata Writer Summary Timeout (Sec)",
            "description": "Maximum time to wait for the metadata writer to return final scan stats before failing the scan job.",
            "display_group": "Metadata Processing",
        },
        {
            "key": setting_keys.SYSTEM_PARALLEL_METADATA_WRITER_JOIN_TIMEOUT_SECONDS,
            "value": "30",
            "category": "system",
            "data_type": "int",
            "label": "Metadata Writer Join Timeout (Sec)",
            "description": "Grace period to wait for the metadata writer process to exit cleanly before force termination.",
            "display_group": "Metadata Processing",
        },
        {
            "key": setting_keys.SYSTEM_PARALLEL_IMAGE_PROCESSING,
            "value": "false",
            "category": "system",
            "data_type": "bool",
            "label": "Enable Parallel Image Processing",
            "description": "Use multiple CPU cores to speed up thumbnail generation. May increase system load.",
            "display_group": "Thumbnail Processing",
        },
        {
            "key": setting_keys.SYSTEM_PARALLEL_IMAGE_WORKERS,
            "value": "0",
            "category": "system",
            "data_type": "select",
            "label": "Parallel Image Worker Count",
            "description": "Control how many CPU cores are used for thumbnail generation.",
            "display_group": "Thumbnail Processing",
            "options": generate_worker_options()
        },
        {
            "key": setting_keys.SYSTEM_PARALLEL_IMAGE_WRITER_SUMMARY_TIMEOUT_SECONDS,
            "value": "180",
            "category": "system",
            "data_type": "int",
            "label": "Thumbnail Writer Summary Timeout (Sec)",
            "description": "Maximum time to wait for the thumbnail writer to return final stats before failing the job.",
            "display_group": "Thumbnail Processing",
        },
        {
            "key": setting_keys.SYSTEM_PARALLEL_IMAGE_WRITER_JOIN_TIMEOUT_SECONDS,
            "value": "30",
            "category": "system",
            "data_type": "int",
            "label": "Thumbnail Writer Join Timeout (Sec)",
            "description": "Grace period to wait for the thumbnail writer process to exit cleanly before force termination.",
            "display_group": "Thumbnail Processing",
        },

        {
            "key": setting_keys.BACKUP_RETENTION_DAYS, "value": "7",
            "category": "backup", "data_type": "int",
            "label": "Backup Retention (Days)"
        },
        {
            "key": setting_keys.GENERAL_LOG_LEVEL,
            "value": "INFO",
            "category": "general",
            "data_type": "select",
            "label": "Logging Level",
            "description": "Server restart required for this change to take effect.",
            "options": [
                {"label": "Debug", "value": "DEBUG"},
                {"label": "Info", "value": "INFO"},
                {"label": "Warning", "value": "WARNING"},
                {"label": "Error", "value": "ERROR"},
            ]
        },
        {
            "key": setting_keys.SERVER_OPDS_ENABLED, "value": "false",
            "category": "server", "data_type": "bool",
            "label": "Enable OPDS Feed",
            "description": "Allows external readers (Chunky, Panels) to access library via /opds using Basic Auth."
        },
        {
            "key": setting_keys.SERVER_DOWNLOADS_ENABLED, "value": "true",
            "category": "server", "data_type": "bool",
            "label": "Allow Comic Downloads",
            "description": "Lets users download original comic files from the web UI and OPDS. Turn off per user in Users. OPDS readers need downloads to open comics. Admins can always download."
        },
        {
            "key": setting_keys.SERVER_UPDATE_CHECK_ENABLED, "value": "true",
            "category": "server", "data_type": "bool",
            "label": "Check for Updates",
            "description": "Checks GitHub for a newer Parker release once a day and notifies admins, and shows update badges on the admin dashboard and About page. Turning this off stops Parker contacting GitHub for updates."
        },
        {
            "key": setting_keys.INTEGRATIONS_EXTERNAL_REVIEWS_ENABLED,
            "value": "false",
            "category": "server",
            "data_type": "bool",
            "label": "Enable External Critic Reviews",
            "description": "Fetch and cache attributed critic review summaries from supported external sources when users view an issue.",
            "display_group": "External Reviews",
        },
        {
            "key": setting_keys.FEATURES_NOTIFICATIONS_ENABLED,
            "value": "true",
            "category": "features",
            "data_type": "bool",
            "label": "Enable Notifications",
            "description": "Shows the notification bell and lets Parker tell users about things like new features. Turning this off hides the bell and stops new notifications.",
        },
        {
            "key": setting_keys.FEATURES_PROBLEM_REPORTS_ENABLED,
            "value": "true",
            "category": "features",
            "data_type": "bool",
            "label": "Enable Problem Reports",
            "description": "Lets readers report a problem with a comic, such as missing pages or a bad scan, from the reader and the comic page. Turn off per user in Users. Turning this off hides the report buttons; existing reports stay under Admin > Problems.",
        },
        {
            "key": setting_keys.FEATURES_USER_THEMES_ENABLED,
            "value": "true",
            "category": "features",
            "data_type": "bool",
            "label": "Enable User Themes",
            "description": "Lets readers pick their own site theme and accent color in Account Settings. Turning this off hides those choices and shows everyone the default theme under Appearance; readers' picks are kept for when it's turned back on.",
        },
        {
            "key": setting_keys.SECURITY_LOGIN_LOCKOUT_ATTEMPTS,
            "value": "5",
            "category": "security",
            "data_type": "int",
            "label": "Failed Sign-ins Before Lockout",
            "description": "Locks an account after this many wrong passwords in a row, from the sign-in page or an OPDS reader. Admins can unlock accounts early in Users. Set to 0 to turn lockout off.",
            "min_value": 0,
            "validation_label": "Failed sign-ins before lockout",
        },
        {
            "key": setting_keys.SECURITY_LOGIN_LOCKOUT_MINUTES,
            "value": "15",
            "category": "security",
            "data_type": "int",
            "label": "Lockout Length (Minutes)",
            "description": "How long a locked account stays locked. Sessions that are already signed in keep working.",
            "min_value": 1,
            "validation_label": "Lockout length",
            "unit_label": "minutes",
        },
        {
            # Internal: the last version whose What's New entries were announced.
            "key": setting_keys.NOTIFICATIONS_WHATS_NEW_LAST_VERSION,
            "value": "",
            "category": "system",
            "data_type": "string",
            "label": "Last Announced Version",
            "is_hidden": True,
        },
        {
            # Internal: the last year whose Year in Review was announced.
            "key": setting_keys.NOTIFICATIONS_YEAR_IN_REVIEW_LAST_YEAR,
            "value": "0",
            "category": "system",
            "data_type": "int",
            "label": "Last Announced Year in Review",
            "is_hidden": True,
        },
        {
            # Internal: the last newer release admins were told about.
            "key": setting_keys.NOTIFICATIONS_UPDATE_LAST_VERSION,
            "value": "",
            "category": "system",
            "data_type": "string",
            "label": "Last Announced Update",
            "is_hidden": True,
        },


    ]

    @classmethod
    def min_value_for(cls, key: str) -> Optional[int]:
        definition = cls._definition_for(key)
        if not definition or "min_value" not in definition:
            return None
        return int(definition["min_value"])

    @classmethod
    def _definition_for(cls, key: str) -> Optional[Dict[str, Any]]:
        for definition in cls.DEFAULTS:
            if definition["key"] == key:
                return definition
        return None

    @classmethod
    def _definition_order(cls) -> Dict[str, int]:
        return {
            definition["key"]: index
            for index, definition in enumerate(cls.DEFAULTS)
        }

    def initialize_defaults(self):
        """
        Seeds default settings and updates metadata (labels, descriptions) for existing ones.
        Does NOT overwrite existing 'values' to preserve user configuration.
        """
        # 1. Fetch all existing settings mapped by key for fast lookup
        existing_settings = {
            s.key: s
            for s in self.db.query(SystemSetting).all()
        }

        for default in self.DEFAULTS:

            key = default["key"]

            if key not in existing_settings:
                # Case 1: New Setting -> Create it fully (including default value)
                obj = SystemSetting(**self._stored_setting_kwargs(default))
                self.db.add(obj)
            else:
                # Case 2: Existing Setting -> Sync metadata only
                # We update definitions to match the code, but we generally
                # DO NOT touch 'value' so we don't overwrite user preferences.
                setting = existing_settings[key]

                # Update metadata fields
                setting.label = default.get("label")
                setting.description = default.get("description")
                setting.category = default.get("category")
                setting.data_type = default.get("data_type")

                # Update 'options' if your model supports it (JSON column)
                # This ensures new dropdown choices appear in the UI.
                if "options" in default:
                    setting.options = default["options"]

                if "depends_on" in default:
                    setting.depends_on = default["depends_on"]

                if key == setting_keys.UI_LOGIN_STATIC_COVER and setting.value not in STATIC_COVERS:
                    setting.value = default["value"]

                if key == setting_keys.UI_LOGIN_BACKGROUND_STYLE and setting.value == "random_covers":
                    setting.value = default["value"]

                if "min_value" in default:
                    try:
                        setting.value = self._normalize_int_setting(setting, setting.value, default)
                    except SettingValidationError:
                        setting.value = str(default["min_value"])

                # NOTE: If we strictly needed to force-update a value (e.g. security patch),
                # we would need explicit logic here, but usually we leave .value alone.

        self.db.commit()

    def get_all_grouped(self) -> Dict[str, List[SystemSetting]]:
        """Returns settings grouped by category for the UI"""
        settings = self.db.query(SystemSetting).filter(SystemSetting.is_hidden == False).all()
        definition_order = self._definition_order()
        settings.sort(key=lambda setting: definition_order.get(setting.key, len(definition_order)))

        grouped = {}
        for s in settings:
            s.value = self._cast_value(s.value, s.data_type)  # Cast for API
            self._attach_runtime_metadata(s)
            if s.category not in grouped:
                grouped[s.category] = []
            grouped[s.category].append(s)

        return grouped

    def get(self, key: str) -> Any:
        """Get a single setting value (Casted)"""
        setting = self.db.query(SystemSetting).filter(SystemSetting.key == key).first()
        if not setting:
            return None
        return self._cast_value(setting.value, setting.data_type)

    def update(self, key: str, value: Any) -> SystemSetting:
        setting = self.db.query(SystemSetting).filter(SystemSetting.key == key).first()
        if not setting:
            raise ValueError("Setting not found")

        definition = self._definition_for(key) or {}

        # Convert to string for storage
        if setting.data_type == "bool":
            setting.value = str(value).lower()  # "true"/"false"
        else:
            normalized_value = str(value).strip()

            if key == setting_keys.GENERAL_APP_NAME and len(normalized_value) > SERVER_DISPLAY_NAME_MAX_LENGTH:
                raise SettingValidationError(
                    f"Server display name must be {SERVER_DISPLAY_NAME_MAX_LENGTH} characters or fewer"
                )

            if setting.data_type == "int":
                normalized_value = self._normalize_int_setting(setting, normalized_value, definition)

            setting.value = normalized_value

        self.db.commit()
        self.db.refresh(setting)

        # Clear the read-cache so the app sees the change immediately
        invalidate_settings_cache()

        # Cast the value back to Python type (bool/int) so the API returns
        # actual JSON booleans, not strings like "false".
        setting.value = self._cast_value(setting.value, setting.data_type)
        self._attach_runtime_metadata(setting)

        return setting

    def _cast_value(self, value: str, data_type: str) -> Any:
        """Convert DB String -> Python Type"""
        if value is None: return None
        if data_type == "int":
            return int(value)
        if data_type == "bool":
            return value.lower() in ('true', '1', 't', 'yes')
        return value

    def _normalize_int_setting(
        self,
        setting: SystemSetting,
        value: Any,
        definition: Dict[str, Any],
    ) -> str:
        label = definition.get("validation_label", setting.label or setting.key)
        try:
            number = int(str(value).strip())
        except (TypeError, ValueError):
            raise SettingValidationError(f"{label} must be a whole number")

        min_value = definition.get("min_value")
        if min_value is not None and number < int(min_value):
            unit_label = definition.get("unit_label")
            minimum = f"{min_value} {unit_label}" if unit_label else str(min_value)
            raise SettingValidationError(
                f"{label} must be at least {minimum}"
            )

        return str(number)

    def _attach_runtime_metadata(self, setting: SystemSetting):
        definition = self._definition_for(setting.key) or {}
        for field in SETTING_RUNTIME_METADATA_FIELDS:
            setattr(setting, field, definition.get(field))

    def _stored_setting_kwargs(self, definition: Dict[str, Any]) -> Dict[str, Any]:
        column_names = set(SystemSetting.__table__.columns.keys())
        return {
            key: value
            for key, value in definition.items()
            if key in column_names
        }
