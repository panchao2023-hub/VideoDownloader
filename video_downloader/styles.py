from .app_paths import asset_path


APP_STYLE = """
QMainWindow, QWidget#centralRoot {
    background: #f4f7fb;
}

QWidget {
    color: #172033;
    font-family: "Microsoft YaHei UI";
    font-size: 13px;
}

QLabel, QCheckBox, QWidget#scrollContent, QWidget#rightPane,
QFrame#fieldBox {
    background: transparent;
}

QScrollArea {
    background: transparent;
    border: none;
}

QFrame#topBar {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
        stop:0 #ffffff, stop:1 #fbfdff);
    border: 1px solid #e0e7f1;
    border-radius: 16px;
}

QFrame#card, QFrame#settingsCard, QFrame#accessCard,
QFrame#advancedCard, QFrame#actionCard {
    background: #ffffff;
    border: 1px solid #e1e8f2;
    border-radius: 15px;
}

QFrame#accessCard {
    background: #fbfdff;
    border-color: #d8e4f6;
}

QFrame#actionCard {
    background: #ffffff;
    border-color: #d5e1f3;
}

QLabel#appLogo {
    background: transparent;
    border: none;
}

QLabel#appTitle {
    color: #101828;
    font-size: 21px;
    font-weight: 700;
}

QLabel#subtitle, QLabel#muted, QLabel#footnote, QLabel#mutedSmall {
    color: #667085;
}

QLabel#subtitle {
    font-size: 12px;
}

QLabel#mutedSmall {
    font-size: 11px;
}

QLabel#footnote {
    color: #7b8798;
    font-size: 10px;
    padding: 0 2px;
}

QLabel#sectionTitle {
    color: #182230;
    font-size: 15px;
    font-weight: 700;
}

QLabel#fieldLabel {
    color: #4b5870;
    font-size: 12px;
    font-weight: 600;
}

QLabel#mediaTitle {
    color: #101828;
    font-size: 17px;
    font-weight: 700;
    padding-top: 2px;
}

QLabel#environmentSummary {
    color: #526075;
    font-size: 11px;
    font-weight: 600;
}

QLabel#toolBadge, QLabel#statusPill, QLabel#privacyBadge {
    border-radius: 9px;
    padding: 4px 9px;
    font-size: 11px;
    font-weight: 600;
}

QLabel#toolBadge[state="ready"] {
    color: #067647;
    background: #ecfdf3;
    border: 1px solid #a6f4c5;
}

QLabel#toolBadge[state="warning"] {
    color: #b54708;
    background: #fffaeb;
    border: 1px solid #fedf89;
}

QLabel#toolBadge[state="error"] {
    color: #b42318;
    background: #fef3f2;
    border: 1px solid #fecdca;
}

QLabel#statusPill {
    color: #475467;
    background: #f2f4f7;
    border: 1px solid #e4e7ec;
}

QLabel#statusPill[state="ready"] {
    color: #175cd3;
    background: #eff8ff;
    border-color: #b2ddff;
}

QLabel#statusPill[state="success"] {
    color: #067647;
    background: #ecfdf3;
    border-color: #a6f4c5;
}

QLabel#statusPill[state="error"] {
    color: #b42318;
    background: #fef3f2;
    border-color: #fecdca;
}

QLabel#privacyBadge {
    color: #175cd3;
    background: #eff8ff;
    border: 1px solid #b2ddff;
}

QLabel#authStatus {
    color: #526075;
    background: #f2f5f9;
    border: 1px solid #e4e9f0;
    border-radius: 8px;
    padding: 5px 8px;
    font-size: 11px;
}

QLabel#authStatus[state="ready"] {
    color: #175cd3;
    background: #eff8ff;
    border-color: #b2ddff;
}

QLabel#authStatus[state="success"] {
    color: #067647;
    background: #ecfdf3;
    border-color: #a6f4c5;
}

QLabel#authStatus[state="warning"] {
    color: #b54708;
    background: #fffaeb;
    border-color: #fedf89;
}

QLabel#compatibilityNotice {
    color: #934f00;
    background: #fff8e8;
    border: 1px solid #f3d28b;
    border-radius: 9px;
    padding: 8px 10px;
    font-size: 12px;
}

QLineEdit, QComboBox, QSpinBox {
    min-height: 24px;
    color: #101828;
    background: #f8fafc;
    border: 1px solid #cfd8e6;
    border-radius: 9px;
    padding: 6px 10px;
    selection-background-color: #316ee8;
}

QLineEdit:hover, QComboBox:hover, QSpinBox:hover {
    border-color: #9dacbf;
    background: #ffffff;
}

QLineEdit:focus, QComboBox:focus, QSpinBox:focus {
    border: 1px solid #3b73e8;
    background: #ffffff;
}

QLineEdit:disabled, QComboBox:disabled, QSpinBox:disabled {
    color: #98a2b3;
    background: #f2f4f7;
}

QSpinBox {
    padding-right: 34px;
}

QSpinBox::up-button, QSpinBox::down-button {
    subcontrol-origin: border;
    width: 26px;
    background: #f1f5f9;
    border-left: 1px solid #d6deea;
}

QSpinBox::up-button {
    subcontrol-position: top right;
    border-top-right-radius: 8px;
}

QSpinBox::down-button {
    subcontrol-position: bottom right;
    border-top: 1px solid #d6deea;
    border-bottom-right-radius: 8px;
}

QSpinBox::up-button:hover, QSpinBox::down-button:hover {
    background: #e8f0ff;
}

QSpinBox::up-button:pressed, QSpinBox::down-button:pressed {
    background: #d9e6ff;
}

QSpinBox::up-button:disabled, QSpinBox::down-button:disabled {
    background: #eef1f5;
}

QSpinBox::up-arrow {
    image: url("__SPIN_UP_ICON__");
    width: 10px;
    height: 6px;
}

QSpinBox::down-arrow {
    image: url("__SPIN_DOWN_ICON__");
    width: 10px;
    height: 6px;
}

QSpinBox::up-arrow:disabled {
    image: url("__SPIN_UP_DISABLED_ICON__");
}

QSpinBox::down-arrow:disabled {
    image: url("__SPIN_DOWN_DISABLED_ICON__");
}

QComboBox::drop-down {
    width: 30px;
    border: none;
}

QComboBox QAbstractItemView {
    color: #172033;
    background: #ffffff;
    border: 1px solid #d0d8e5;
    selection-color: #ffffff;
    selection-background-color: #316ee8;
    padding: 5px;
    outline: none;
}

QCheckBox {
    min-height: 36px;
    color: #344054;
    spacing: 8px;
}

QCheckBox::indicator {
    width: 17px;
    height: 17px;
    border: 1px solid #98a2b3;
    border-radius: 5px;
    background: #ffffff;
}

QCheckBox::indicator:hover {
    border-color: #4f7ce8;
}

QCheckBox::indicator:checked {
    background: #316ee8;
    border-color: #316ee8;
}

QPushButton {
    min-height: 24px;
    color: #344054;
    background: #ffffff;
    border: 1px solid #cfd8e6;
    border-radius: 9px;
    padding: 6px 14px;
    font-weight: 600;
}

QPushButton:hover {
    background: #f8fafc;
    border-color: #9dacbf;
}

QPushButton:pressed {
    background: #eef2f7;
}

QPushButton:disabled {
    color: #98a2b3;
    background: #f2f4f7;
    border-color: #e4e7ec;
}

QPushButton#primaryButton {
    color: #ffffff;
    background: #316ee8;
    border-color: #316ee8;
}

QPushButton#primaryButton:hover {
    background: #255ed2;
    border-color: #255ed2;
}

QPushButton#secondaryButton {
    color: #344054;
    background: #ffffff;
}

QPushButton#dangerButton {
    color: #b42318;
    background: #fff8f7;
    border-color: #f7c9c5;
}

QPushButton#dangerButton:hover {
    background: #fef3f2;
    border-color: #fda29b;
}

QPushButton#dangerButton:disabled {
    color: #b7a0a0;
    background: #f8f5f5;
    border-color: #ebe5e5;
}

QToolButton#updateButton, QToolButton#headerActionButton {
    min-height: 20px;
    color: #344054;
    background: #ffffff;
    border: 1px solid #cfd8e6;
    border-radius: 9px;
    padding: 3px 9px;
    font-size: 11px;
    font-weight: 600;
}

QToolButton#updateButton:hover, QToolButton#headerActionButton:hover {
    background: #f8fafc;
    border-color: #9dacbf;
}

QMenu {
    color: #172033;
    background: #ffffff;
    border: 1px solid #d5dce8;
    border-radius: 8px;
    padding: 6px;
}

QMenu::item {
    padding: 7px 24px 7px 10px;
    border-radius: 6px;
}

QMenu::item:selected {
    color: #175cd3;
    background: #eff6ff;
}

QTableWidget {
    color: #172033;
    background: #ffffff;
    alternate-background-color: #f8fafc;
    border: 1px solid #d8e0ec;
    border-radius: 10px;
    gridline-color: #e9edf3;
    selection-color: #175cd3;
    selection-background-color: #eaf2ff;
    outline: none;
}

QTableWidget::item {
    padding: 7px 8px;
}

QHeaderView::section {
    color: #475467;
    background: #f4f7fb;
    border: none;
    border-bottom: 1px solid #d8e0ec;
    padding: 8px;
    font-weight: 600;
}

QProgressBar {
    min-height: 18px;
    color: #344054;
    background: #e8edf5;
    border: none;
    border-radius: 8px;
    text-align: center;
    font-size: 11px;
    font-weight: 600;
}

QProgressBar::chunk {
    background: #316ee8;
    border-radius: 8px;
}

QPlainTextEdit#logOutput {
    color: #d7e0ef;
    background: #111827;
    border: 1px solid #202a3b;
    border-radius: 11px;
    padding: 11px;
    selection-color: #ffffff;
    selection-background-color: #365a9d;
    font-family: "Cascadia Mono", "Consolas";
    font-size: 11px;
}

QSplitter::handle {
    background: transparent;
    width: 4px;
}

QScrollBar:vertical {
    width: 8px;
    background: transparent;
    margin: 3px 0;
}

QScrollBar::handle:vertical {
    min-height: 32px;
    background: #c8d1df;
    border-radius: 4px;
}

QScrollBar::handle:vertical:hover {
    background: #9caabe;
}

QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {
    height: 0;
    background: transparent;
}

QStatusBar {
    color: #667085;
    background: #ffffff;
    border-top: 1px solid #e4e9f1;
    font-size: 11px;
}

QToolTip {
    color: #ffffff;
    background: #202939;
    border: 1px solid #344054;
    padding: 6px;
}
"""

APP_STYLE = (
    APP_STYLE.replace("__SPIN_UP_ICON__", asset_path("spin-up.svg").as_posix())
    .replace("__SPIN_DOWN_ICON__", asset_path("spin-down.svg").as_posix())
    .replace(
        "__SPIN_UP_DISABLED_ICON__",
        asset_path("spin-up-disabled.svg").as_posix(),
    )
    .replace(
        "__SPIN_DOWN_DISABLED_ICON__",
        asset_path("spin-down-disabled.svg").as_posix(),
    )
)
