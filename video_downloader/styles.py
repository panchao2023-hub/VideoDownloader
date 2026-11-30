from .app_paths import asset_path

APP_STYLE = """
QMainWindow, QWidget#centralRoot, QDialog {
    background: #F5F5F7;
}

QWidget {
    color: #1D1D1F;
    font-family: "SF Pro Text", "SF Pro Display", "PingFang SC", "Segoe UI Variable Text", "Microsoft YaHei UI", "Segoe UI", sans-serif;
    font-size: 13px;
}

QLabel, QCheckBox, QWidget#scrollContent, QWidget#rightPane,
QFrame#fieldBox, QWidget#transparentContainer {
    background: transparent;
}

QScrollArea {
    background: transparent;
    border: none;
}

QFrame#topBar {
    background: #FFFFFF;
    border: 1px solid #E8E8ED;
    border-radius: 16px;
}

QFrame#appLogoWrap {
    background: transparent;
    border: none;
}

QFrame#envCapsule {
    background: #F5F5F7;
    border: none;
    border-radius: 10px;
}

QFrame#headerDivider, QFrame#subtleDivider {
    background: #E8E8ED;
}

QFrame#headerDivider {
    min-width: 1px;
    max-width: 1px;
}

QFrame#subtleDivider {
    min-height: 1px;
    max-height: 1px;
}

QFrame#card, QFrame#urlCard, QFrame#settingsCard, QFrame#accessCard,
QFrame#advancedCard, QFrame#playlistCard, QFrame#dialogCard {
    background: #FFFFFF;
    border: 1px solid #E8E8ED;
    border-radius: 16px;
}

QFrame#sessionBox {
    background: #F5F5F7;
    border: none;
    border-radius: 12px;
}

QFrame#urlCard[dragActive="true"] {
    background: #F2F8FF;
    border: 1.5px solid #007AFF;
}

QFrame#actionCard {
    background: #FFFFFF;
    border: 1px solid #E2E2E8;
    border-radius: 16px;
}

QFrame#browserToolbar {
    background: #FFFFFF;
    border: 1px solid #E8E8ED;
    border-radius: 12px;
}

QFrame#addressPill {
    background: #F2F2F7;
    border: none;
    border-radius: 8px;
}

QLabel#appLogo {
    background: transparent;
    border: none;
}

QLabel#appTitle {
    color: #1D1D1F;
    font-size: 18px;
    font-weight: 600;
}

QLabel#versionPill {
    color: #6E6E73;
    background: #F2F2F7;
    border: none;
    border-radius: 8px;
    padding: 2px 8px;
    font-size: 11px;
    font-weight: 600;
}

QLabel#subtitle, QLabel#muted {
    color: #6E6E73;
    font-size: 12px;
}

QLabel#mutedSmall {
    color: #86868B;
    font-size: 11px;
}

QLabel#footnote {
    color: #86868B;
    font-size: 11px;
    padding: 0 2px;
}

QLabel#emptyStateTitle {
    color: #6E6E73;
    font-size: 13px;
    font-weight: 600;
}

QLabel#progressReadout {
    color: #007AFF;
    font-size: 12px;
    font-weight: 600;
}

QLabel#progressReadout[state="idle"] {
    color: #86868B;
    font-weight: 500;
}

QLabel#progressReadout[state="success"] {
    color: #1D7A39;
}

QLabel#progressReadout[state="error"] {
    color: #D70015;
}

QLabel#sectionTitle {
    color: #1D1D1F;
    font-size: 14px;
    font-weight: 600;
}

QLabel#cardGroupTitle {
    color: #1D1D1F;
    font-size: 13px;
    font-weight: 600;
}

QLabel#fieldLabel {
    color: #6E6E73;
    font-size: 12px;
    font-weight: 500;
}

QLabel#mediaTitle {
    color: #1D1D1F;
    font-size: 15px;
    font-weight: 600;
    padding-top: 1px;
}

QLabel#mediaThumbnail {
    color: #86868B;
    background: #F2F2F7;
    border: 1px solid #E5E5EA;
    border-radius: 10px;
    font-size: 11px;
    font-weight: 500;
}

QLabel#mediaThumbnail[hasCover="true"] {
    background: transparent;
    border: none;
}

QLabel#mediaSpecChip {
    color: #3A3A3C;
    background: #F2F2F7;
    border: none;
    border-radius: 6px;
    padding: 2px 8px;
    font-size: 11px;
    font-weight: 600;
}

QFrame#envDot {
    min-width: 8px;
    max-width: 8px;
    min-height: 8px;
    max-height: 8px;
    border-radius: 4px;
    background: #34C759;
    border: none;
}

QFrame#envDot[state="ready"] {
    background: #34C759;
}

QFrame#envDot[state="warning"] {
    background: #FF9500;
}

QFrame#envDot[state="error"] {
    background: #FF3B30;
}

QLabel#environmentSummary {
    color: #3A3A3C;
    font-size: 11px;
    font-weight: 600;
    padding-right: 2px;
}

QLabel#toolBadge, QLabel#statusPill, QLabel#privacyBadge {
    border: none;
    border-radius: 7px;
    padding: 3px 9px;
    font-size: 11px;
    font-weight: 600;
}

QLabel#toolBadge {
    padding: 2px 7px;
    border-radius: 6px;
}

QLabel#toolBadge[state="ready"] {
    color: #1D7A39;
    background: rgba(52, 199, 89, 0.12);
}

QLabel#toolBadge[state="warning"] {
    color: #B25000;
    background: rgba(255, 149, 0, 0.14);
}

QLabel#toolBadge[state="error"] {
    color: #D70015;
    background: rgba(255, 59, 48, 0.13);
}

QLabel#statusPill {
    color: #6E6E73;
    background: #F2F2F7;
    border-radius: 9px;
}

QLabel#statusPill[state="ready"] {
    color: #0066CC;
    background: rgba(0, 122, 255, 0.11);
}

QLabel#statusPill[state="success"] {
    color: #1D7A39;
    background: rgba(52, 199, 89, 0.13);
}

QLabel#statusPill[state="error"] {
    color: #D70015;
    background: rgba(255, 59, 48, 0.12);
}

QLabel#privacyBadge {
    color: #6E6E73;
    background: #F2F2F7;
    border-radius: 9px;
    font-weight: 500;
}

QLabel#authStatus {
    color: #6E6E73;
    background: #F5F5F7;
    border: none;
    border-radius: 9px;
    padding: 7px 11px;
    font-size: 11px;
}

QLabel#authStatus[state="ready"] {
    color: #0055B3;
    background: rgba(0, 122, 255, 0.08);
}

QLabel#authStatus[state="success"] {
    color: #1D7A39;
    background: rgba(52, 199, 89, 0.11);
}

QLabel#authStatus[state="warning"] {
    color: #9A4600;
    background: rgba(255, 149, 0, 0.12);
}

QLabel#compatibilityNotice {
    color: #9A4600;
    background: rgba(255, 149, 0, 0.12);
    border: none;
    border-radius: 10px;
    padding: 8px 12px;
    font-size: 12px;
}

QLineEdit {
    min-height: 24px;
    color: #1D1D1F;
    background: #F2F2F7;
    border: 1px solid rgba(0, 0, 0, 0.05);
    border-radius: 10px;
    padding: 6px 11px;
    selection-color: #FFFFFF;
    selection-background-color: #007AFF;
}

QLineEdit#urlInput {
    min-height: 26px;
    padding: 7px 12px;
    font-size: 13px;
    background: #F2F2F7;
    border: 1px solid rgba(0, 0, 0, 0.06);
    border-radius: 11px;
}

QLineEdit:hover, QLineEdit#urlInput:hover {
    background: #EBEBF0;
    border-color: rgba(0, 0, 0, 0.11);
}

QLineEdit:focus, QLineEdit#urlInput:focus {
    background: #FFFFFF;
    border: 1.5px solid #007AFF;
}

QComboBox, QSpinBox {
    min-height: 24px;
    color: #1D1D1F;
    background: #FFFFFF;
    border: 1px solid #D2D2D7;
    border-radius: 10px;
    padding: 6px 11px;
    selection-color: #FFFFFF;
    selection-background-color: #007AFF;
}

QComboBox:hover, QSpinBox:hover {
    background: #FAFAFC;
    border-color: #B8B8BF;
}

QComboBox:focus, QSpinBox:focus {
    background: #FFFFFF;
    border: 1.5px solid #007AFF;
}

QLineEdit:disabled, QComboBox:disabled, QSpinBox:disabled {
    color: #AEAEB2;
    background: #F5F5F7;
    border-color: #E8E8ED;
}

QComboBox {
    padding: 6px 26px 6px 11px;
}

QComboBox::drop-down {
    subcontrol-origin: border;
    subcontrol-position: top right;
    width: 24px;
    border: none;
    background: transparent;
}

QComboBox::down-arrow {
    image: url("__CHEVRON_SELECT_ICON__");
    width: 12px;
    height: 14px;
}

QComboBox::down-arrow:disabled {
    image: url("__CHEVRON_SELECT_DISABLED_ICON__");
}

QComboBox QAbstractItemView {
    color: #1D1D1F;
    background: #FFFFFF;
    border: 1px solid #D2D2D7;
    border-radius: 11px;
    selection-color: #FFFFFF;
    selection-background-color: #007AFF;
    padding: 5px;
    outline: none;
}

QComboBox QAbstractItemView::item {
    min-height: 28px;
    padding: 4px 10px;
    border-radius: 7px;
}

QSpinBox {
    padding: 5px 30px 5px 8px;
}

QSpinBox QLineEdit {
    background: transparent;
    border: none;
    padding: 0 4px;
}

QSpinBox::up-button, QSpinBox::down-button {
    subcontrol-origin: border;
    width: 24px;
    background: #F5F5F7;
    border-left: 1px solid #E5E5EA;
}

QSpinBox::up-button {
    subcontrol-position: top right;
    border-top-right-radius: 9px;
}

QSpinBox::down-button {
    subcontrol-position: bottom right;
    border-top: 1px solid #E5E5EA;
    border-bottom-right-radius: 9px;
}

QSpinBox::up-button:hover, QSpinBox::down-button:hover {
    background: #E8E8ED;
}

QSpinBox::up-button:pressed, QSpinBox::down-button:pressed {
    background: #D8D8DF;
}

QSpinBox::up-button:disabled, QSpinBox::down-button:disabled {
    background: #F5F5F7;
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

QCheckBox {
    min-height: 32px;
    color: #1D1D1F;
    spacing: 8px;
}

QFrame#dialogCard QCheckBox {
    min-height: 26px;
}

QCheckBox:disabled {
    color: #AEAEB2;
}

QCheckBox::indicator {
    width: 17px;
    height: 17px;
    border: 1.5px solid #C7C7CC;
    border-radius: 5px;
    background: #FFFFFF;
}

QCheckBox::indicator:hover {
    border-color: #007AFF;
}

QCheckBox::indicator:checked {
    background: #007AFF;
    border-color: #007AFF;
    image: url("__CHECK_WHITE_ICON__");
}

QCheckBox::indicator:checked:hover {
    background: #0066D6;
    border-color: #0066D6;
}

QCheckBox::indicator:checked:disabled {
    background: #E5E5EA;
    border-color: #D2D2D7;
    image: url("__CHECK_DISABLED_ICON__");
}

QPushButton {
    min-height: 24px;
    color: #1D1D1F;
    background: #F2F2F7;
    border: 1px solid rgba(0, 0, 0, 0.04);
    border-radius: 10px;
    padding: 6px 14px;
    font-weight: 500;
}

QPushButton:hover {
    color: #1D1D1F;
    background: #E5E5EA;
    border-color: rgba(0, 0, 0, 0.08);
}

QPushButton:pressed {
    background: #D8D8DF;
}

QPushButton:disabled {
    color: #AEAEB2;
    background: #F5F5F7;
    border-color: transparent;
}

QPushButton#primaryButton {
    color: #FFFFFF;
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 #1A8CFF, stop:1 #007AFF);
    border: none;
    font-weight: 600;
}

QPushButton#primaryButton:hover {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 #007AFF, stop:1 #0066D6);
}

QPushButton#primaryButton:pressed {
    background: #0055B3;
}

QPushButton#primaryButton:disabled {
    color: #AEAEB2;
    background: #E5E5EA;
}

QPushButton#primaryButton[hero="true"] {
    font-size: 14px;
    font-weight: 600;
    border-radius: 12px;
}

QPushButton#secondaryButton {
    color: #1D1D1F;
    background: #F2F2F7;
    border: 1px solid rgba(0, 0, 0, 0.04);
    font-weight: 500;
}

QPushButton#secondaryButton:hover {
    color: #1D1D1F;
    background: #E5E5EA;
    border-color: rgba(0, 0, 0, 0.08);
}

QPushButton#secondaryButton:pressed {
    background: #D8D8DF;
}

QPushButton#secondaryButton:disabled, QPushButton#ghostButton:disabled {
    color: #AEAEB2;
    background: #F5F5F7;
    border-color: transparent;
}

QDialog QPushButton#secondaryButton {
    background: #FFFFFF;
    border: 1px solid #DCDCE2;
}

QDialog QPushButton#secondaryButton:hover {
    background: #F2F2F7;
    border-color: #C7C7CC;
}

QDialog QPushButton#secondaryButton:disabled {
    color: #AEAEB2;
    background: rgba(0, 0, 0, 0.03);
    border: 1px solid rgba(0, 0, 0, 0.05);
}

QFrame#dialogCard QPushButton#secondaryButton {
    background: #F2F2F7;
    border: 1px solid rgba(0, 0, 0, 0.04);
}

QFrame#dialogCard QPushButton#secondaryButton:hover {
    background: #E5E5EA;
    border-color: rgba(0, 0, 0, 0.08);
}

QPushButton#ghostButton {
    min-height: 20px;
    color: #0066CC;
    background: rgba(0, 122, 255, 0.08);
    border: none;
    border-radius: 8px;
    padding: 3px 10px;
    font-size: 11px;
    font-weight: 600;
}

QPushButton#ghostButton:hover {
    color: #0055B3;
    background: rgba(0, 122, 255, 0.15);
}

QPushButton#ghostButton:pressed {
    background: rgba(0, 122, 255, 0.22);
}

QPushButton#dangerButton {
    color: #D70015;
    background: #F2F2F7;
    border: 1px solid transparent;
    font-weight: 500;
}

QPushButton#dangerButton:hover {
    color: #B80012;
    background: rgba(255, 59, 48, 0.12);
    border-color: rgba(255, 59, 48, 0.20);
}

QPushButton#dangerButton:pressed {
    background: rgba(255, 59, 48, 0.18);
}

QPushButton#dangerButton:disabled {
    color: #C7C7CC;
    background: #F5F5F7;
    border-color: transparent;
}

QDialog QPushButton#dangerButton {
    background: #FFFFFF;
    border: 1px solid rgba(215, 0, 21, 0.22);
}

QDialog QPushButton#dangerButton:disabled {
    color: #AEAEB2;
    background: rgba(0, 0, 0, 0.03);
    border: 1px solid rgba(0, 0, 0, 0.05);
}

QToolButton#updateButton, QToolButton#headerActionButton {
    min-height: 26px;
    color: #1D1D1F;
    background: #F5F5F7;
    border: 1px solid rgba(0, 0, 0, 0.04);
    border-radius: 9px;
    padding: 4px 11px;
    font-size: 12px;
    font-weight: 500;
}

QToolButton#updateButton {
    padding-right: 22px;
}

QToolButton#updateButton::menu-indicator {
    image: url("__CHEVRON_DOWN_ICON__");
    subcontrol-origin: padding;
    subcontrol-position: right center;
    right: 7px;
    width: 10px;
    height: 10px;
}

QToolButton#updateButton:hover, QToolButton#headerActionButton:hover {
    color: #1D1D1F;
    background: #E8E8ED;
    border-color: rgba(0, 0, 0, 0.07);
}

QToolButton#updateButton:pressed, QToolButton#headerActionButton:pressed {
    background: #DCDCE2;
}

QToolButton#headerActionButton[hasBadge="true"] {
    color: #0066CC;
    background: rgba(0, 122, 255, 0.11);
    border-color: rgba(0, 122, 255, 0.22);
    font-weight: 600;
}

QToolButton#headerActionButton[hasBadge="true"]:hover {
    background: rgba(0, 122, 255, 0.17);
    border-color: rgba(0, 122, 255, 0.30);
}

QMenu {
    color: #1D1D1F;
    background: #FFFFFF;
    border: 1px solid #D2D2D7;
    border-radius: 12px;
    padding: 6px;
}

QMenu::separator {
    height: 1px;
    background: #E8E8ED;
    margin: 5px 8px;
}

QMenu::item {
    padding: 6px 24px 6px 12px;
    border-radius: 7px;
}

QMenu::item:selected {
    color: #FFFFFF;
    background: #007AFF;
}

QTableWidget {
    color: #1D1D1F;
    background: #FFFFFF;
    alternate-background-color: #FAFAFC;
    border: 1px solid #E8E8ED;
    border-radius: 12px;
    gridline-color: #F2F2F7;
    selection-color: #0055B3;
    selection-background-color: rgba(0, 122, 255, 0.10);
    outline: none;
}

QTableWidget#embeddedTable {
    border: none;
    background: #FFFFFF;
    border-radius: 10px;
}

QTableWidget::item {
    padding: 7px 11px;
}

QHeaderView::section {
    color: #86868B;
    background: #FAFAFC;
    border: none;
    border-bottom: 1px solid #ECECF0;
    padding: 8px 11px;
    font-size: 11px;
    font-weight: 600;
}

QProgressBar {
    min-height: 8px;
    max-height: 8px;
    color: transparent;
    background: #E5E5EA;
    border: none;
    border-radius: 4px;
    text-align: center;
    font-size: 1px;
}

QProgressBar::chunk {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
        stop:0 #007AFF, stop:1 #32ADE6);
    border-radius: 4px;
}

QProgressBar[state="success"]::chunk {
    background: #34C759;
    border-radius: 4px;
}

QProgressBar[state="error"] {
    background: rgba(255, 59, 48, 0.16);
}

QProgressBar[state="error"]::chunk {
    background: #FF3B30;
    border-radius: 4px;
}

QPlainTextEdit#batchUrlInput {
    color: #1D1D1F;
    background: #FFFFFF;
    border: 1px solid #E8E8ED;
    border-radius: 12px;
    padding: 12px 14px;
    selection-color: #FFFFFF;
    selection-background-color: #007AFF;
    font-family: "SF Mono", "Cascadia Mono", "Consolas", "Microsoft YaHei UI";
    font-size: 12px;
}

QPlainTextEdit#batchUrlInput:focus {
    border: 1.5px solid #007AFF;
}

QPlainTextEdit#logOutput {
    color: #E5E5EA;
    background: #1C1C1E;
    border: 1px solid #2C2C2E;
    border-radius: 11px;
    padding: 10px 12px;
    selection-color: #FFFFFF;
    selection-background-color: #007AFF;
    font-family: "SF Mono", "Cascadia Mono", "Consolas", "Microsoft YaHei UI";
    font-size: 11px;
}

QSplitter::handle {
    background: transparent;
    width: 12px;
}

QScrollBar:vertical {
    width: 6px;
    background: transparent;
    margin: 4px 0;
}

QScrollBar::handle:vertical {
    min-height: 32px;
    background: rgba(0, 0, 0, 0.18);
    border-radius: 3px;
}

QScrollBar::handle:vertical:hover {
    background: rgba(0, 0, 0, 0.32);
}

QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {
    height: 0;
    background: transparent;
}

QScrollBar:horizontal {
    height: 6px;
    background: transparent;
    margin: 0 4px;
}

QScrollBar::handle:horizontal {
    min-width: 32px;
    background: rgba(0, 0, 0, 0.18);
    border-radius: 3px;
}

QScrollBar::handle:horizontal:hover {
    background: rgba(0, 0, 0, 0.32);
}

QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal,
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {
    width: 0;
    background: transparent;
}

QStatusBar {
    color: #86868B;
    background: transparent;
    border-top: none;
    margin: 0 10px 2px 10px;
    font-size: 11px;
}

QStatusBar::item {
    border: none;
}

QToolTip {
    color: #F5F5F7;
    background: #1D1D1F;
    border: 1px solid #3A3A3C;
    border-radius: 8px;
    padding: 6px 10px;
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
    .replace("__CHEVRON_DOWN_ICON__", asset_path("chevron-down.svg").as_posix())
    .replace(
        "__CHEVRON_DOWN_DISABLED_ICON__",
        asset_path("chevron-down-disabled.svg").as_posix(),
    )
    .replace("__CHEVRON_SELECT_ICON__", asset_path("chevron-select.svg").as_posix())
    .replace(
        "__CHEVRON_SELECT_DISABLED_ICON__",
        asset_path("chevron-select-disabled.svg").as_posix(),
    )
    .replace("__CHECK_WHITE_ICON__", asset_path("check-white.svg").as_posix())
    .replace(
        "__CHECK_DISABLED_ICON__",
        asset_path("check-disabled.svg").as_posix(),
    )
)
