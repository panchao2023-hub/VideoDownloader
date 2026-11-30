from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QSettings, QStandardPaths

from .models import (
    ALLOWED_FILENAME_RULES,
    ALLOWED_RATE_LIMITS_MBPS,
    OptionValidationError,
    validate_proxy_url,
)

SETTINGS_ORGANIZATION = "LocalVideoTools"
SETTINGS_APPLICATION = "VideoDownloader"
LEGACY_SETTINGS_APPLICATIONS: tuple[str, ...] = ("视频下载器", "简易视频下载器")
MIGRATION_MARKER_KEY = "settings_migrated"

MIGRATABLE_KEYS: tuple[str, ...] = (
    "output_dir",
    "fragments",
    "filename_rule",
    "rate_limit_mbps",
    "embed_media_info",
    "prevent_duplicates",
    "automatic_retries",
    "auto_update_ytdlp",
    "auto_update_app",
    "auto_install_dependencies",
    "yt_dlp_last_update_check",
    "app_last_update_check",
    "deps_last_install_check",
    "proxy",
    "custom_cookie_file",
    "auto_analyze_on_paste",
    "prefer_compatible_codec",
)


def default_output_dir() -> str:
    downloads = QStandardPaths.writableLocation(
        QStandardPaths.StandardLocation.DownloadLocation
    )
    base = Path(downloads) if downloads else (Path.home() / "Downloads")
    return str(base / "视频下载")


@dataclass(frozen=True, slots=True)
class AppSettings:
    output_dir: str
    fragments: int = 4
    filename_rule: str = "title_id"
    rate_limit_mbps: int | None = None
    embed_media_info: bool = False
    prevent_duplicates: bool = True
    automatic_retries: int = 2
    auto_update_ytdlp: bool = True
    auto_update_app: bool = True
    auto_install_dependencies: bool = True
    proxy: str | None = None
    custom_cookie_file: str = ""
    auto_analyze_on_paste: bool = True
    prefer_compatible_codec: bool = True


class SettingsStore:
    """Typed QSettings wrapper with one-time migration from legacy app names."""

    def __init__(
        self,
        settings: QSettings | None = None,
        *,
        legacy_sources: Sequence[QSettings] | None = None,
    ) -> None:
        self._is_external = settings is not None
        self._settings = (
            settings
            if settings is not None
            else QSettings(SETTINGS_ORGANIZATION, SETTINGS_APPLICATION)
        )
        if legacy_sources is not None:
            self._migrate_from(legacy_sources)
        elif not self._is_external:
            self._migrate_from(
                tuple(
                    QSettings(SETTINGS_ORGANIZATION, legacy_name)
                    for legacy_name in LEGACY_SETTINGS_APPLICATIONS
                )
            )

    @property
    def qsettings(self) -> QSettings:
        return self._settings

    @property
    def is_external(self) -> bool:
        return self._is_external

    def _migrate_from(self, sources: Sequence[QSettings]) -> bool:
        if self._bool_value(MIGRATION_MARKER_KEY, False):
            return False
        migrated = False
        for source in sources:
            for key in MIGRATABLE_KEYS:
                if not self._settings.contains(key) and source.contains(key):
                    self._settings.setValue(key, source.value(key))
                    migrated = True
        self._settings.setValue(MIGRATION_MARKER_KEY, True)
        return migrated

    def load(self) -> AppSettings:
        raw_output = self._str_value("output_dir", "").strip()
        output_dir = raw_output or default_output_dir()
        fragments = max(1, min(8, self._int_value("fragments", 4)))

        raw_rule = self._str_value("filename_rule", "title_id").strip()
        filename_rule = (
            raw_rule if raw_rule in ALLOWED_FILENAME_RULES else "title_id"
        )

        raw_rate = self._int_value("rate_limit_mbps", 0) or None
        rate_limit_mbps = (
            raw_rate if raw_rate in ALLOWED_RATE_LIMITS_MBPS else None
        )

        embed_media_info = self._bool_value("embed_media_info", False)
        prevent_duplicates = self._bool_value("prevent_duplicates", True)
        automatic_retries = max(0, min(3, self._int_value("automatic_retries", 2)))
        auto_update_ytdlp = self._bool_value("auto_update_ytdlp", True)
        auto_update_app = self._bool_value("auto_update_app", True)
        auto_install_dependencies = self._bool_value(
            "auto_install_dependencies", True
        )

        raw_proxy = self._str_value("proxy", "").strip()
        try:
            proxy = validate_proxy_url(raw_proxy)
        except OptionValidationError:
            proxy = None

        custom_cookie_file = self._str_value("custom_cookie_file", "").strip()
        auto_analyze_on_paste = self._bool_value("auto_analyze_on_paste", True)
        prefer_compatible_codec = self._bool_value("prefer_compatible_codec", True)

        return AppSettings(
            output_dir=output_dir,
            fragments=fragments,
            filename_rule=filename_rule,
            rate_limit_mbps=rate_limit_mbps,
            embed_media_info=embed_media_info,
            prevent_duplicates=prevent_duplicates,
            automatic_retries=automatic_retries,
            auto_update_ytdlp=auto_update_ytdlp,
            auto_update_app=auto_update_app,
            auto_install_dependencies=auto_install_dependencies,
            proxy=proxy,
            custom_cookie_file=custom_cookie_file,
            auto_analyze_on_paste=auto_analyze_on_paste,
            prefer_compatible_codec=prefer_compatible_codec,
        )

    def save(self, values: AppSettings) -> None:
        self._settings.setValue("output_dir", values.output_dir.strip())
        self._settings.setValue("fragments", max(1, min(8, int(values.fragments))))
        self._settings.setValue("filename_rule", values.filename_rule)
        self._settings.setValue("rate_limit_mbps", values.rate_limit_mbps or 0)
        self._settings.setValue("embed_media_info", bool(values.embed_media_info))
        self._settings.setValue(
            "prevent_duplicates", bool(values.prevent_duplicates)
        )
        self._settings.setValue(
            "automatic_retries",
            max(0, min(3, int(values.automatic_retries))),
        )
        self._settings.setValue(
            "auto_update_ytdlp", bool(values.auto_update_ytdlp)
        )
        self._settings.setValue("auto_update_app", bool(values.auto_update_app))
        self._settings.setValue(
            "auto_install_dependencies", bool(values.auto_install_dependencies)
        )
        self._settings.setValue("proxy", values.proxy or "")
        self._settings.setValue(
            "custom_cookie_file", values.custom_cookie_file.strip()
        )
        self._settings.setValue(
            "auto_analyze_on_paste", bool(values.auto_analyze_on_paste)
        )
        self._settings.setValue(
            "prefer_compatible_codec", bool(values.prefer_compatible_codec)
        )

    def set_auto_update_ytdlp(self, enabled: bool) -> None:
        self._settings.setValue("auto_update_ytdlp", bool(enabled))

    def set_auto_update_app(self, enabled: bool) -> None:
        self._settings.setValue("auto_update_app", bool(enabled))

    def set_auto_install_dependencies(self, enabled: bool) -> None:
        self._settings.setValue("auto_install_dependencies", bool(enabled))

    def last_ytdlp_update_check(self) -> int:
        return max(0, self._int_value("yt_dlp_last_update_check", 0))

    def set_last_ytdlp_update_check(self, timestamp: int) -> None:
        self._settings.setValue("yt_dlp_last_update_check", max(0, int(timestamp)))

    def last_app_update_check(self) -> int:
        return max(0, self._int_value("app_last_update_check", 0))

    def set_last_app_update_check(self, timestamp: int) -> None:
        self._settings.setValue("app_last_update_check", max(0, int(timestamp)))

    def last_dependency_check(self) -> int:
        return max(0, self._int_value("deps_last_install_check", 0))

    def set_last_dependency_check(self, timestamp: int) -> None:
        self._settings.setValue("deps_last_install_check", max(0, int(timestamp)))

    def set_custom_cookie_file(self, path: str) -> None:
        self._settings.setValue("custom_cookie_file", path.strip())

    def _str_value(self, key: str, default: str) -> str:
        if not self._settings.contains(key):
            return default
        try:
            value = self._settings.value(key, default, type=str)
        except (TypeError, ValueError):
            return default
        return str(value) if value is not None else default

    def _int_value(self, key: str, default: int) -> int:
        if not self._settings.contains(key):
            return default
        try:
            raw = self._settings.value(key, default, type=int)
            if isinstance(raw, (int, float, str)):
                return int(raw)
        except (TypeError, ValueError):
            return default
        return default

    def _bool_value(self, key: str, default: bool) -> bool:
        if not self._settings.contains(key):
            return default
        try:
            return bool(self._settings.value(key, default, type=bool))
        except (TypeError, ValueError):
            return default
