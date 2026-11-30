from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication

_SESSION_APP: QApplication | None = None


def ensure_qapp() -> QApplication:
    global _SESSION_APP
    existing = QApplication.instance()
    if isinstance(existing, QApplication):
        _SESSION_APP = existing
        return existing
    created = QApplication([])
    _SESSION_APP = created
    return created


@pytest.fixture(autouse=True)
def _cleanup_qt_top_level_widgets():
    global _SESSION_APP
    existing = QApplication.instance()
    if isinstance(existing, QApplication) and _SESSION_APP is None:
        _SESSION_APP = existing
    yield
    app = QApplication.instance()
    if not isinstance(app, QApplication):
        return
    if _SESSION_APP is None:
        _SESSION_APP = app
    for widget in list(app.topLevelWidgets()):
        widget.close()
        widget.deleteLater()
    app.processEvents()
