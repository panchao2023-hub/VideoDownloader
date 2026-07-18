import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from video_downloader.dialogs import BatchAddDialog, SettingsDialog


def test_batch_dialog_deduplicates_nonempty_lines() -> None:
    app = QApplication.instance() or QApplication([])
    dialog = BatchAddDialog()
    dialog.url_input.setPlainText(
        "https://example.com/1\n\n https://example.com/2 \nhttps://example.com/1"
    )
    assert dialog.urls() == (
        "https://example.com/1",
        "https://example.com/2",
    )
    dialog.close()


def test_settings_dialog_returns_centralized_download_defaults(tmp_path) -> None:
    app = QApplication.instance() or QApplication([])
    dialog = SettingsDialog(
        output_dir=str(tmp_path),
        fragments=4,
        automatic_retries=2,
        filename_rule="uploader_title",
        rate_limit_mbps=5,
        embed_media_info=True,
        prevent_duplicates=True,
        auto_update_ytdlp=True,
        auto_update_app=True,
    )

    values = dialog.values()

    assert values["output_dir"] == str(tmp_path)
    assert values["automatic_retries"] == 2
    assert values["filename_rule"] == "uploader_title"
    assert values["rate_limit_mbps"] == 5
    assert values["auto_update_app"] is True
    dialog.close()
