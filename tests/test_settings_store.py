from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QSettings

from video_downloader.settings_store import (
    MIGRATION_MARKER_KEY,
    SETTINGS_APPLICATION,
    SETTINGS_ORGANIZATION,
    AppSettings,
    SettingsStore,
)


def make_ini(path: Path) -> QSettings:
    return QSettings(str(path), QSettings.Format.IniFormat)


def test_settings_store_migrates_legacy_sources_by_priority_once(tmp_path: Path) -> None:
    recent_legacy = make_ini(tmp_path / "legacy_v11.ini")
    older_legacy = make_ini(tmp_path / "legacy_v10.ini")
    target_ini = make_ini(tmp_path / "current.ini")

    recent_legacy.setValue("output_dir", str(tmp_path / "recent_downloads"))
    recent_legacy.setValue("rate_limit_mbps", 10)
    older_legacy.setValue("output_dir", str(tmp_path / "old_downloads"))
    older_legacy.setValue("fragments", 6)

    store = SettingsStore(
        target_ini,
        legacy_sources=(recent_legacy, older_legacy),
    )
    loaded = store.load()

    assert SETTINGS_ORGANIZATION == "LocalVideoTools"
    assert SETTINGS_APPLICATION == "VideoDownloader"
    assert loaded.output_dir == str(tmp_path / "recent_downloads")
    assert loaded.fragments == 6
    assert loaded.rate_limit_mbps == 10
    assert target_ini.value(MIGRATION_MARKER_KEY, False, type=bool) is True

    # Subsequent changes to legacy files must not overwrite migrated settings
    recent_legacy.setValue("output_dir", str(tmp_path / "mutated_later"))
    reloaded = SettingsStore(
        target_ini,
        legacy_sources=(recent_legacy, older_legacy),
    ).load()
    assert reloaded.output_dir == str(tmp_path / "recent_downloads")


def test_settings_store_round_trip_and_invalid_value_sanitization(tmp_path: Path) -> None:
    ini = make_ini(tmp_path / "settings.ini")
    store = SettingsStore(ini)

    saved = AppSettings(
        output_dir=str(tmp_path / "videos"),
        fragments=8,
        filename_rule="uploader_title",
        rate_limit_mbps=5,
        embed_media_info=True,
        prevent_duplicates=False,
        automatic_retries=3,
        auto_update_ytdlp=False,
        auto_update_app=False,
        auto_install_dependencies=False,
        proxy="http://127.0.0.1:7890/",
        custom_cookie_file=str(tmp_path / "cookies.txt"),
    )
    store.save(saved)
    store.set_last_ytdlp_update_check(12345)
    store.set_last_app_update_check(67890)

    loaded = store.load()
    assert loaded.output_dir == str(tmp_path / "videos")
    assert loaded.fragments == 8
    assert loaded.filename_rule == "uploader_title"
    assert loaded.rate_limit_mbps == 5
    assert loaded.embed_media_info is True
    assert loaded.prevent_duplicates is False
    assert loaded.automatic_retries == 3
    assert loaded.auto_update_ytdlp is False
    assert loaded.auto_update_app is False
    assert loaded.auto_install_dependencies is False
    assert loaded.proxy == "http://127.0.0.1:7890"
    assert loaded.custom_cookie_file == str(tmp_path / "cookies.txt")
    assert store.last_ytdlp_update_check() == 12345
    assert store.last_app_update_check() == 67890

    # Tamper with raw INI values and ensure safe fallbacks
    ini.setValue("fragments", 99)
    ini.setValue("automatic_retries", -5)
    ini.setValue("filename_rule", "unsafe_rule")
    ini.setValue("rate_limit_mbps", 999)
    ini.setValue("proxy", "ftp://bad-proxy")

    sanitized = store.load()
    assert sanitized.fragments == 8
    assert sanitized.automatic_retries == 0
    assert sanitized.filename_rule == "title_id"
    assert sanitized.rate_limit_mbps is None
    assert sanitized.proxy is None
