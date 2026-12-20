"""PySide6 desktop GUI for AchLocalizer.

The window is intentionally usable without any technical knowledge:

* left — detected Steam games (name + App ID), or open any ``.bin`` schema;
* centre — achievements table with original title/description, editable
  translation title/description, missing-translation markers and change
  status; search and filters by text/ID, only untranslated, only changed;
* right — achievement card with original and translated preview;
* toolbar — open schema/project, save project, export/import, build a file,
  install into Steam (with backup + verification) and restore a backup.

All destructive actions ask for confirmation and go through
:mod:`achlocalizer.core.backup` (backup → atomic write → read-back verify →
automatic rollback on failure).
"""

from __future__ import annotations

import json
import os
import sys
import threading
import traceback
from string import Template
from typing import Any, Optional

from PySide6.QtCore import QObject, QSettings, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QColor, QFont, QFontDatabase, QIcon, QKeySequence, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QProgressDialog,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QToolBar,
    QVBoxLayout,
    QWidget,
)

from .. import APP_NAME, __version__
from ..catalog import (
    load_translation_file as load_catalog_translation,
    translation_from_project,
    write_catalog_index,
    write_translation_file,
)
from ..core.backup import (
    annotate_current_file_states,
    atomic_write,
    default_backup_root,
    install_schema,
    list_backups,
    restore_backup,
    sha256_bytes,
)
from ..core.kv import parse_kv_binary
from ..core.languages import LANGUAGES, catalogue, language_label, normalize_language
from ..core.processes import is_steam_running
from ..core.schema import SteamSchema
from ..formats import export_document
from ..localization.project import FORMAT_NAME, FieldState, LocalizationProject, ProjectItem
from ..steam.artwork import (
    STEAM_API_KEY_ENV,
    STEAMGRIDDB_API_KEY_ENV,
    ArtworkError,
    GameArtwork,
    achievement_icon_for,
    cached_game_art,
    default_artwork_root,
    download_achievement_icon,
    download_direct_cdn_icon,
    fetch_steam_schema_icons,
    fetch_steamgriddb_art,
    find_local_game_art,
    is_hash_icon_file,
    load_achievement_icon_map,
    load_game_art,
)
from ..steam.autoinstall import auto_install
from ..steam.discovery import SteamDiscovery, SteamGame, SteamNotFoundError
from ..steam.guard import (
    autostart_status,
    install_autostart,
    register_installed,
    remove_autostart,
)
from .icons import make_icon
from .publish import PublishDialog
from .settings import SettingsDialog

__all__ = ["MainWindow", "main"]

# ======================================================================
# AchLocalizer design system (light / dark themes)
# ======================================================================
# Tokens mirror the site's CSS variables.  Two themes: light (default) and
# dark.  Brand green #26A66B is the single action accent; white text on it is
# only 3.11:1, so filled action buttons use --brand-action (#187148, ~6:1 with
# white) as required by the contrast section of DESIGN.md.  Statuses are
# shown as tinted surfaces with neutral (ink/white) text, never as a colored
# dot or same-hue text on a colored fill.

LIGHT = {
    "name": "light",
    "page_bg": "#F1F3F5",
    "card_bg": "#FFFFFF",
    "card_alt_bg": "#F7F9FB",
    "input_bg": "#FFFFFF",
    "input_bg_card": "#F1F3F5",
    "input_text": "#121417",
    "placeholder": "#828993",
    "text": "#121417",
    "text_strong": "#0B0C0F",
    "muted": "#5F6772",
    "hover": "#E4E8EC",
    "btn_bg": "#F1F3F5",
    "btn_hover": "#E2E7EC",
    "btn_pressed": "#D5DCE3",
    "chip_bg": "#FFFFFF",
    "chip_text": "#26292D",
    "brand": "#26A66B",
    "brand_action": "#187148",
    "brand_action_hover": "#145C3B",
    "brand_action_pressed": "#104C32",
    "brand_text": "#187148",
    "on_brand": "#FFFFFF",
    "focus": "#26A66B",
    "list_selected_bg": "#187148",
    "list_selected_text": "#FFFFFF",
    "table_selected_bg": "#C9EBD9",
    "header_bg": "#121417",
    "header_text": "#FFFFFF",
    "header_muted": "#CED4DA",
    "header_input_bg": "#26292D",
    "header_input_text": "#FFFFFF",
    "header_input_hover": "#30343A",
    "header_input_focus": "#7DCBA5",
    "table_header_bg": "#F1F3F5",
    "table_header_text": "#26292D",
    "id_bg": "#F4F6F8",
    "id_text": "#495057",
    "orig_bg": "#F8F9FA",
    "orig_text": "#495057",
    "tr_bg": "#FFFFFF",
    "tr_text": "#121417",
    "missing_bg": "#FFF0C2",
    "missing_text": "#0B0C0F",
    "changed_bg": "#D5EFE3",
    "changed_text": "#0B0C0F",
    "legacy_bg": "#DEE2E6",
    "legacy_text": "#495057",
    "status_complete_bg": "#D5EFE3",
    "status_partial_bg": "#FFF0C2",
    "status_untranslated_bg": "#FFD6D6",
    "status_unsupported_bg": "#DEE2E6",
    "status_changed_bg": "#CEE9FD",
    "status_text": "#0B0C0F",
    "btn_disabled_bg": "#E9ECEF",
    "check_bg": "#CED4DA",
    "check_bg_hover": "#B9C2CC",
    "divider": "#E3E8ED",
    "scroll_handle": "#CED4DA",
    "scroll_handle_hover": "#ADB5BD",
    "chevron": "chevron_light.png",
    "shadow_alpha": 34,
    "shadow_blur": 24,
}

DARK = {
    "name": "dark",
    "page_bg": "#121417",
    "card_bg": "#1C1E22",
    "card_alt_bg": "#22262B",
    "input_bg": "#26292D",
    "input_bg_card": "#26292D",
    "input_text": "#F1F3F5",
    "placeholder": "#8A939E",
    "text": "#F1F3F5",
    "text_strong": "#FFFFFF",
    "muted": "#ADB5BD",
    "hover": "#2B3036",
    "btn_bg": "#26292D",
    "btn_hover": "#30343A",
    "btn_pressed": "#3A4048",
    "chip_bg": "#1C1E22",
    "chip_text": "#F1F3F5",
    "brand": "#26A66B",
    "brand_action": "#187148",
    "brand_action_hover": "#1E8A58",
    "brand_action_pressed": "#145C3B",
    "brand_text": "#7DCBA5",
    "on_brand": "#FFFFFF",
    "focus": "#26A66B",
    "list_selected_bg": "#187148",
    "list_selected_text": "#FFFFFF",
    "table_selected_bg": "#1F4A39",
    "header_bg": "#1C1E22",
    "header_text": "#FFFFFF",
    "header_muted": "#CED4DA",
    "header_input_bg": "#121417",
    "header_input_text": "#F1F3F5",
    "header_input_hover": "#1F2328",
    "header_input_focus": "#26A66B",
    "table_header_bg": "#26292D",
    "table_header_text": "#F1F3F5",
    "id_bg": "#22262B",
    "id_text": "#ADB5BD",
    "orig_bg": "#1C1E22",
    "orig_text": "#ADB5BD",
    "tr_bg": "#1C1E22",
    "tr_text": "#F1F3F5",
    "missing_bg": "#4D3700",
    "missing_text": "#FFFFFF",
    "changed_bg": "#104C32",
    "changed_text": "#FFFFFF",
    "legacy_bg": "#26292D",
    "legacy_text": "#ADB5BD",
    "status_complete_bg": "#104C32",
    "status_partial_bg": "#4D3700",
    "status_untranslated_bg": "#6D1414",
    "status_unsupported_bg": "#26292D",
    "status_changed_bg": "#084066",
    "status_text": "#FFFFFF",
    "btn_disabled_bg": "#1C1E22",
    "check_bg": "#495057",
    "check_bg_hover": "#5A636D",
    "divider": "#2B3036",
    "scroll_handle": "#495057",
    "scroll_handle_hover": "#6C757D",
    "chevron": "chevron_dark.png",
    "shadow_alpha": 150,
    "shadow_blur": 30,
}

THEMES = {"light": LIGHT, "dark": DARK}

COL_KEY = 0
COL_ORIG_TITLE = 1
COL_TR_TITLE = 2
COL_ORIG_DESC = 3
COL_TR_DESC = 4
COL_STATUS = 5

STATUS_RU = {
    "complete": "переведено",
    "partial": "частично",
    "untranslated": "не переведено",
    "unsupported": "legacy — только чтение",
}

# Light-theme cell colors, kept as module constants for tests and external use.
COLOR_MISSING = QColor(LIGHT["missing_bg"])
COLOR_CHANGED = QColor(LIGHT["changed_bg"])
COLOR_LEGACY = QColor(LIGHT["legacy_bg"])
COLOR_ORIGINAL = QColor(LIGHT["orig_bg"])
COLOR_ID = QColor(LIGHT["id_bg"])

_QSS_TEMPLATE = Template(
    """
* { font-family: "Montserrat"; }
QMainWindow { background-color: $page_bg; }
QDialog, QMessageBox, QInputDialog { background-color: $card_bg; }
QWidget#centralArea { background-color: $page_bg; }
QLabel { background: transparent; color: $text; }
QToolTip { background-color: $header_bg; color: $header_text; border: none; padding: 6px 8px; font-size: 12px; }

/* ---------- floating toolbar card (menu-style, radius lg) ---------- */
QFrame#toolbarCard { background-color: $card_bg; border: none; border-radius: 16px; }
QToolBar { background: transparent; border: none; spacing: 0px; padding: 0px; }
QToolBar::separator { background-color: $divider; width: 1px; margin: 9px 6px; }
QToolButton { background: transparent; color: $text; border: none; border-radius: 12px; padding: 8px 5px; font-size: 14px; font-weight: 600; }
QToolButton:hover { background-color: $hover; }
QToolButton:pressed { background-color: $btn_pressed; }
QToolButton:focus { border: 2px solid $focus; padding: 6px 3px; }
QToolButton:disabled { color: $placeholder; background: transparent; }
QToolButton[variant="primary"] { background-color: $brand_action; color: $on_brand; padding: 8px 13px; }
QToolButton[variant="primary"]:hover { background-color: $brand_action_hover; }
QToolButton[variant="primary"]:pressed { background-color: $brand_action_pressed; }
QToolButton[variant="primary"]:focus { border: 2px solid $focus; padding: 6px 11px; }
QToolButton[variant="primary"]:disabled { background-color: $btn_disabled_bg; color: $placeholder; }
QToolButton[variant="ghost"] { color: $muted; font-weight: 500; padding: 8px 7px; }
QToolButton[variant="ghost"]:hover { background-color: $hover; color: $text; }
QPushButton#statusLink { background: transparent; color: $muted; padding: 4px 8px; font-size: 12px; font-weight: 500; border-radius: 8px; }
QPushButton#statusLink:hover { background-color: $hover; color: $text; }
QPushButton#statusLink:focus { border: 2px solid $focus; padding: 2px 6px; }

/* ---------- cards ---------- */
QFrame#leftPanel, QFrame#gameHeaderCard, QFrame#tableCard, QFrame#cardFrame { border: none; }
QFrame#leftPanel { background-color: $card_bg; border-radius: 24px; }
QFrame#gameHeaderCard { background-color: $header_bg; border-radius: 24px; }
QFrame#tableCard { background-color: $card_bg; border-radius: 24px; }
QFrame#cardFrame { background-color: $card_bg; border-radius: 24px; }
QFrame#filterBar { background: transparent; border: none; }
QSplitter::handle { background: transparent; }

/* ---------- typography ---------- */
QLabel#panelTitle { font-size: 20px; font-weight: 700; color: $text_strong; }
QLabel#cardSub { color: $muted; font-size: 12px; font-weight: 500; }
QLabel#schemaTitle { color: $header_text; font-size: 24px; font-weight: 700; }
QLabel#schemaSub { color: $header_muted; font-size: 12px; font-weight: 500; }
QLabel#headerCaption { color: $header_muted; font-size: 12px; font-weight: 500; }
QLabel#cardHeading { font-size: 20px; font-weight: 700; color: $text_strong; }
QLabel#sectionTitle { font-size: 12px; font-weight: 700; color: $muted; }
QLabel#sectionTitleAccent { font-size: 12px; font-weight: 700; color: $brand_text; }
QLabel#caption { font-size: 12px; font-weight: 500; color: $muted; }
QLabel#valueLabel { font-size: 16px; font-weight: 400; color: $text; }
QLabel#statsLabel { background-color: $chip_bg; color: $chip_text; border-radius: 8px; padding: 8px 12px; font-size: 12px; font-weight: 600; }
QLabel#cardStatus { font-size: 12px; font-weight: 600; border-radius: 8px; padding: 9px 11px; color: $status_text; background-color: $status_unsupported_bg; }
QLabel#cardStatus[state="complete"] { background-color: $status_complete_bg; color: $status_text; }
QLabel#cardStatus[state="partial"] { background-color: $status_partial_bg; color: $status_text; }
QLabel#cardStatus[state="untranslated"] { background-color: $status_untranslated_bg; color: $status_text; }
QLabel#cardStatus[state="unsupported"] { background-color: $status_unsupported_bg; color: $status_text; }
QLabel#cardStatus[state="changed"] { background-color: $status_changed_bg; color: $status_text; }
QLabel#cardStatus[state="none"] { background-color: transparent; color: $muted; padding: 0px; }
QLabel#cardIcon { background-color: $orig_bg; border-radius: 16px; }
QLabel#cardIcon[hasIcon="true"] { background: transparent; }
QLabel#headerLogo { background: transparent; }
QLabel#headerCover { background: transparent; }
QLabel#dialogTitle { font-size: 20px; font-weight: 700; color: $text_strong; }
QLabel#dialogText { font-size: 14px; font-weight: 400; color: $text; }
QLabel#sectionLabel { font-size: 12px; font-weight: 700; color: $brand_text; }
QFrame#settingsCard { background-color: $card_alt_bg; border-radius: 16px; }

/* ---------- inputs ---------- */
QLineEdit { background-color: $input_bg; color: $input_text; border: 2px solid transparent; border-radius: 8px; padding: 7px 10px; font-size: 14px; selection-background-color: $brand_action; selection-color: $on_brand; }
QLineEdit:focus { border: 2px solid $focus; }
QLineEdit:disabled { color: $placeholder; }
QLineEdit#cardSearch { background-color: $input_bg_card; }
QLineEdit#cardSearch:focus { background-color: $input_bg; border: 2px solid $focus; }
QComboBox { background-color: $input_bg; color: $input_text; border: 2px solid transparent; border-radius: 8px; padding: 6px 10px; font-size: 14px; font-weight: 500; }
QComboBox:focus { border: 2px solid $focus; }
QComboBox::drop-down { border: none; width: 26px; background: transparent; }
QComboBox::down-arrow { image: url("$chevron_icon"); width: 14px; height: 14px; }
QComboBox QAbstractItemView { background-color: $card_bg; color: $text; border: none; border-radius: 8px; outline: none; padding: 4px; selection-background-color: $brand_action; selection-color: $on_brand; }
QComboBox#headerCombo { background-color: $header_input_bg; color: $header_input_text; border: 2px solid transparent; border-radius: 8px; padding: 6px 10px; padding-right: 28px; font-size: 14px; font-weight: 600; }
QComboBox#headerCombo:hover { background-color: $header_input_hover; }
QComboBox#headerCombo:focus { border: 2px solid $header_input_focus; }
QComboBox#headerCombo::drop-down { border: none; width: 28px; background: transparent; }
QComboBox#headerCombo::down-arrow { image: url("$chevron_dark_icon"); width: 14px; height: 14px; }

/* ---------- buttons ---------- */
QPushButton { background-color: $btn_bg; color: $text_strong; border: none; border-radius: 12px; padding: 8px 10px; font-size: 14px; font-weight: 600; }
QPushButton:hover { background-color: $btn_hover; }
QPushButton:pressed { background-color: $btn_pressed; }
QPushButton:focus { border: 2px solid $focus; padding: 6px 8px; }
QPushButton:disabled { background-color: $btn_disabled_bg; color: $placeholder; }
QPushButton#primaryButton { background-color: $brand_action; color: $on_brand; padding: 10px 18px; }
QPushButton#primaryButton:hover { background-color: $brand_action_hover; }
QPushButton#primaryButton:pressed { background-color: $brand_action_pressed; }
QPushButton#primaryButton:focus { border: 2px solid $focus; padding: 8px 16px; }

/* ---------- checkboxes ---------- */
QCheckBox { color: $text; font-size: 14px; font-weight: 500; spacing: 8px; background: transparent; }
QCheckBox::indicator { width: 18px; height: 18px; border-radius: 4px; background-color: $check_bg; border: none; }
QCheckBox::indicator:hover { background-color: $check_bg_hover; }
QCheckBox::indicator:checked { background-color: $brand_action; image: url("$check_icon"); }
QCheckBox::indicator:focus { border: 2px solid $focus; }

/* ---------- games list ---------- */
QListWidget { background: transparent; border: none; outline: none; font-size: 14px; font-weight: 500; }
QListWidget::item { color: $text; padding: 9px 10px; border-radius: 12px; margin: 1px 0px; }
QListWidget::item:hover { background-color: $hover; }
QListWidget::item:selected { background-color: $list_selected_bg; color: $list_selected_text; }
QListWidget::item:disabled { color: $placeholder; }

/* ---------- table ---------- */
QTableWidget { background-color: $card_bg; alternate-background-color: $card_bg; border: none; gridline-color: transparent; outline: none; font-size: 14px; selection-background-color: $table_selected_bg; selection-color: $status_text; }
QHeaderView { background: transparent; border: none; }
QHeaderView::section { background-color: $table_header_bg; color: $table_header_text; border: none; padding: 5px 10px; font-size: 12px; font-weight: 600; }
QTableCornerButton::section { background-color: $table_header_bg; border: none; }

/* ---------- scroll areas & scrollbars ---------- */
QScrollArea { border: none; background: transparent; }
QScrollArea > QWidget > QWidget { background: transparent; }
QScrollBar:vertical { background: transparent; width: 10px; margin: 2px; }
QScrollBar::handle:vertical { background-color: $scroll_handle; border-radius: 4px; min-height: 28px; }
QScrollBar::handle:vertical:hover { background-color: $scroll_handle_hover; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0px; background: none; border: none; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
QScrollBar:horizontal { background: transparent; height: 10px; margin: 2px; }
QScrollBar::handle:horizontal { background-color: $scroll_handle; border-radius: 4px; min-width: 28px; }
QScrollBar::handle:horizontal:hover { background-color: $scroll_handle_hover; }
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { width: 0px; background: none; border: none; }
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal { background: transparent; }

/* ---------- status bar & dialogs ---------- */
QStatusBar { background: transparent; color: $muted; border: none; }
QStatusBar QLabel { color: $muted; font-size: 12px; font-weight: 500; }
QStatusBar::item { border: none; }
QPlainTextEdit { background-color: $input_bg; color: $input_text; border: none; border-radius: 8px; padding: 8px; font-size: 12px; selection-background-color: $brand_action; selection-color: $on_brand; }
QListWidget#dialogList { background-color: $card_bg; }
"""
)


def build_stylesheet(tokens: dict[str, Any]) -> str:
    """Render the Qt style sheet for a theme from the AchLocalizer design tokens."""
    values = dict(tokens)
    values["check_icon"] = resource_path("assets", "ui", "check.png").replace("\\", "/")
    values["chevron_icon"] = resource_path("assets", "ui", tokens["chevron"]).replace("\\", "/")
    values["chevron_dark_icon"] = resource_path("assets", "ui", "chevron_dark.png").replace("\\", "/")
    return _QSS_TEMPLATE.substitute(values)


_FONTS_LOADED = False


def ensure_fonts() -> str:
    """Register bundled Montserrat faces with Qt."""
    global _FONTS_LOADED
    if not _FONTS_LOADED:
        for name in (
            "Montserrat-Regular.ttf",
            "Montserrat-Medium.ttf",
            "Montserrat-SemiBold.ttf",
            "Montserrat-Bold.ttf",
        ):
            path = resource_path("assets", "fonts", name)
            if os.path.isfile(path):
                QFontDatabase.addApplicationFont(path)
        _FONTS_LOADED = True
    return "Montserrat"


def _decode_error_text(exc: BaseException) -> str:
    return f"{type(exc).__name__}: {exc}"


def resource_path(*parts: str) -> str:
    """Locate a bundled resource both in the source tree and in a PyInstaller build."""
    candidates: list[str] = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(os.path.join(meipass, "achlocalizer", *parts))
        candidates.append(os.path.join(meipass, *parts))
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    candidates.append(os.path.join(here, *parts))
    for candidate in candidates:
        if os.path.exists(candidate):
            return candidate
    return candidates[-1]


def app_icon() -> QIcon:
    for name in ("icon.ico", "icon.png"):
        path = resource_path("assets", name)
        if os.path.isfile(path):
            return QIcon(path)
    return QIcon()


class ArtworkSignals(QObject):
    """Cross-thread notifications for background artwork/icon downloads."""

    art_ready = Signal(str, int)
    icons_meta_ready = Signal(str, int)
    icon_ready = Signal(str, int, str, str)
    error = Signal(str, int, str)


class HeaderCard(QFrame):
    """Dark ink header card with an optional cover-cropped artwork background.

    The background picture (Steam hero image or cover from the local cache /
    SteamGridDB) is drawn with rounded corners of 24 px and darkened by a
    neutral overlay so the white title and language selectors stay readable.
    """

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._bg = QColor("#121417")
        self._overlay = QColor(10, 12, 15, 176)
        self._art: Optional[QPixmap] = None
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)

    def set_colors(self, bg: str, overlay_alpha: int = 176) -> None:
        self._bg = QColor(bg)
        self._overlay = QColor(10, 12, 15, overlay_alpha)
        self.update()

    def set_art(self, pixmap: Optional[QPixmap]) -> None:
        self._art = pixmap if pixmap is not None and not pixmap.isNull() else None
        self.update()

    def art(self) -> Optional[QPixmap]:
        return self._art

    def paintEvent(self, event: Any) -> None:  # noqa: N802 - Qt API name
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        rect = self.rect()
        path = QPainterPath()
        path.addRoundedRect(rect, 24, 24)
        painter.setClipPath(path)
        if self._art is not None:
            scaled = self._art.scaled(
                rect.width(),
                rect.height(),
                Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                Qt.TransformationMode.SmoothTransformation,
            )
            x = (rect.width() - scaled.width()) // 2
            y = (rect.height() - scaled.height()) // 2
            painter.drawPixmap(x, y, scaled)
            # Darken the picture; slightly stronger on the left (title area).
            painter.fillRect(rect, self._overlay)
            painter.fillRect(rect, QColor(8, 10, 13, 42))
        else:
            painter.fillRect(rect, self._bg)
        painter.end()


def _load_pixmap(path: Optional[str]) -> Optional[QPixmap]:
    if not path or not os.path.isfile(path):
        return None
    pixmap = QPixmap(path)
    return None if pixmap.isNull() else pixmap


def _cover_pixmap(path: Optional[str], width: int, height: int, radius: int = 0) -> Optional[QPixmap]:
    """Scale-to-fill ``path`` into width×height and optionally round the corners."""
    pixmap = _load_pixmap(path)
    if pixmap is None:
        return None
    scaled = pixmap.scaled(
        width,
        height,
        Qt.AspectRatioMode.KeepAspectRatioByExpanding,
        Qt.TransformationMode.SmoothTransformation,
    )
    x = max(0, (scaled.width() - width) // 2)
    y = max(0, (scaled.height() - height) // 2)
    cropped = scaled.copy(x, y, width, height)
    if radius <= 0:
        return cropped
    result = QPixmap(width, height)
    result.fill(Qt.GlobalColor.transparent)
    painter = QPainter(result)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    clip = QPainterPath()
    clip.addRoundedRect(0, 0, width, height, radius, radius)
    painter.setClipPath(clip)
    painter.drawPixmap(0, 0, cropped)
    painter.end()
    return result


def _fit_pixmap(path: Optional[str], max_width: int, max_height: int) -> Optional[QPixmap]:
    pixmap = _load_pixmap(path)
    if pixmap is None:
        return None
    return pixmap.scaled(
        max_width,
        max_height,
        Qt.AspectRatioMode.KeepAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )


class MainWindow(QMainWindow):
    def __init__(
        self,
        *,
        steam_root: Optional[str] = None,
        backup_root: Optional[str] = None,
        startup_discover: bool = True,
        theme: Optional[str] = None,
        artwork_root: Optional[str] = None,
        steam_api_key: Optional[str] = None,
        sgdb_api_key: Optional[str] = None,
        direct_cdn_icons: Optional[bool] = None,
    ):
        super().__init__()
        ensure_fonts()
        self._settings = QSettings("AchLocalizer", "AchLocalizer")
        chosen = theme if theme in THEMES else str(self._settings.value("theme", "light") or "light")
        self._theme_name = chosen if chosen in THEMES else "light"
        self._t: dict[str, Any] = THEMES[self._theme_name]
        self.steam_root = steam_root
        self.backup_root = backup_root
        self.discovery: Optional[SteamDiscovery] = None
        self.games: list[SteamGame] = []
        self.project: Optional[LocalizationProject] = None
        self.project_path: Optional[str] = None
        self.schema_path: Optional[str] = None
        self.dirty = False
        self._row_keys: list[str] = []
        self._api_rows: dict[str, list[int]] = {}
        self._updating = False
        self._loading_controls = False

        # artwork & icons
        self._artwork_root = artwork_root or default_artwork_root()
        if steam_api_key is not None:
            self._steam_api_key = steam_api_key.strip()
        else:
            stored_steam = self._settings.value("steam_api_key", None)
            self._steam_api_key = (
                str(stored_steam).strip()
                if stored_steam is not None
                else os.environ.get(STEAM_API_KEY_ENV, "").strip()
            )
        if sgdb_api_key is not None:
            self._sgdb_api_key = sgdb_api_key.strip()
        else:
            stored_sgdb = self._settings.value("steamgriddb_api_key", None)
            self._sgdb_api_key = (
                str(stored_sgdb).strip()
                if stored_sgdb is not None
                else os.environ.get(STEAMGRIDDB_API_KEY_ENV, "").strip()
            )
        if direct_cdn_icons is not None:
            self._direct_cdn_icons = bool(direct_cdn_icons)
        else:
            stored_cdn = self._settings.value("direct_cdn_icons", None)
            self._direct_cdn_icons = True if stored_cdn is None else str(stored_cdn).strip().lower() in ("1", "true", "yes", "on")
        stored_guard_offline = self._settings.value("guard_force_offline", None)
        self._guard_force_offline = (
            False
            if stored_guard_offline is None
            else str(stored_guard_offline).strip().lower() in ("1", "true", "yes", "on")
        )
        self._art_app_id = ""
        self._artwork_seq = 0
        self._icon_meta: dict[str, dict[str, str]] = {}
        self._current_art: Optional[GameArtwork] = None
        self._game_icons: dict[str, Optional[str]] = {}
        self._pending_icon_downloads: set[tuple[str, str]] = set()
        self._art_errors_shown: set[str] = set()
        self._art_signals = ArtworkSignals(self)
        self._art_signals.art_ready.connect(self._on_art_ready)
        self._art_signals.icons_meta_ready.connect(self._on_icons_meta_ready)
        self._art_signals.icon_ready.connect(self._on_icon_ready)
        self._art_signals.error.connect(self._on_art_error)

        self.setWindowTitle(APP_NAME)
        self.setWindowIcon(app_icon())
        base_font = QFont("Montserrat")
        base_font.setPixelSize(14)
        self.setFont(base_font)
        self.resize(1640, 920)
        self.setMinimumSize(1120, 660)
        self._build_actions()
        self._build_ui()
        self.set_theme(self._theme_name, persist=False)
        self._update_ui_state()
        if startup_discover:
            # Deferred so the window paints immediately.
            QTimer.singleShot(0, self.refresh_games)

    # ==================================================================
    # UI construction
    # ==================================================================
    def _build_actions(self) -> None:
        # Text-first menu-style actions (AchLocalizer: text menu items, 44px targets).
        self.act_open_schema = QAction("Открыть схему…", self)
        self.act_open_schema.setShortcut(QKeySequence("Ctrl+O"))
        self.act_open_schema.setToolTip("Открыть файл UserGameStatsSchema_&lt;App ID&gt;.bin (Ctrl+O)")
        self.act_open_schema.triggered.connect(self.open_schema_dialog)

        self.act_open_project = QAction("Открыть проект…", self)
        self.act_open_project.setShortcut(QKeySequence("Ctrl+Shift+O"))
        self.act_open_project.setToolTip("Открыть сохранённый проект локализации (JSON)")
        self.act_open_project.triggered.connect(self.open_project_dialog)

        self.act_save = QAction("Сохранить", self)
        self.act_save.setShortcut(QKeySequence.StandardKey.Save)
        self.act_save.setToolTip("Сохранить проект локализации (Ctrl+S)")
        self.act_save.triggered.connect(self.save_project)

        self.act_save_as = QAction("Сохранить как…", self)
        self.act_save_as.setShortcut(QKeySequence("Ctrl+Shift+S"))
        self.act_save_as.setToolTip("Сохранить проект в новый файл (Ctrl+Shift+S)")
        self.act_save_as.triggered.connect(self.save_project_as)

        self.act_export = QAction("Экспорт…", self)
        self.act_export.setShortcut(QKeySequence("Ctrl+E"))
        self.act_export.setToolTip("Экспорт переводов в CSV, JSON или YAML для переводчиков (Ctrl+E)")
        self.act_export.triggered.connect(self.export_dialog)

        self.act_import = QAction("Импорт…", self)
        self.act_import.setShortcut(QKeySequence("Ctrl+I"))
        self.act_import.setToolTip("Импорт переводов из CSV, JSON или YAML (Ctrl+I)")
        self.act_import.triggered.connect(self.import_dialog)

        self.act_publish = QAction("Опубликовать в каталог…", self)
        self.act_publish.setToolTip(
            "Подготовить файл перевода для общего каталога AchLocalizer (PR в achlocalizer-catalog)"
        )
        self.act_publish.triggered.connect(self.publish_dialog)

        self.act_import_current = QAction("Импортировать текущую локализацию…", self)
        self.act_import_current.setToolTip(
            "Загрузить уже готовый перевод из схемы Steam (.bin) или файла каталога (translation.json) "
            "для доработки и изменений"
        )
        self.act_import_current.triggered.connect(self.import_localization_dialog)

        self.catalog_menu = QMenu("Каталог", self)
        self.catalog_menu.addAction(self.act_publish)
        self.catalog_menu.addAction(self.act_import_current)
        self.act_catalog = QAction("Каталог", self)
        self.act_catalog.setToolTip("Публикация перевода в общий каталог и импорт текущей локализации")
        self.act_catalog.setMenu(self.catalog_menu)

        self.act_build = QAction("Собрать файл…", self)
        self.act_build.setToolTip("Собрать изменённую схему в отдельный .bin, не трогая оригинал")
        self.act_build.triggered.connect(self.build_to_file_dialog)

        self.act_install = QAction("Установить в Steam…", self)
        self.act_install.setToolTip("Установить перевод в схему с резервной копией и проверкой")
        self.act_install.triggered.connect(self.install_dialog)

        self.act_restore = QAction("Восстановить…", self)
        self.act_restore.setToolTip("Восстановить оригинал схемы из резервной копии")
        self.act_restore.triggered.connect(self.restore_dialog)

        self.act_theme = QAction("Тёмная тема", self)
        self.act_theme.setToolTip("Переключить оформление: светлая / тёмная тема AchLocalizer")
        self.act_theme.triggered.connect(self.toggle_theme)

        self.act_about = QAction("О программе", self)
        self.act_about.triggered.connect(self.about_dialog)

        for act in (
            self.act_open_schema,
            self.act_open_project,
            self.act_save,
            self.act_save_as,
            self.act_export,
            self.act_import,
            self.act_publish,
            self.act_import_current,
            self.act_build,
            self.act_install,
            self.act_restore,
            self.act_theme,
            self.act_about,
        ):
            self.addAction(act)
        # Vector icons from assets/ui/icons.svg (recoloured for the active theme).
        self._action_icons: list[tuple[QAction, str, str]] = [
            (self.act_open_schema, "file-open", "text"),
            (self.act_open_project, "folder-open", "text"),
            (self.act_save, "save", "text"),
            (self.act_save_as, "save-plus", "text"),
            (self.act_export, "upload", "text"),
            (self.act_import, "inbox", "text"),
            (self.act_catalog, "folder", "text"),
            (self.act_build, "package", "text"),
            (self.act_install, "install", "on_brand"),
            (self.act_restore, "rotate", "text"),
            (self.act_theme, "theme", "muted"),
            (self.act_about, "info", "muted"),
        ]
        self._update_icons()

    def _build_ui(self) -> None:
        central = QWidget(self)
        central.setObjectName("centralArea")
        central.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        self.setCentralWidget(central)

        # ---------------- floating toolbar card (radius lg, shadow) ----------------
        top_wrap = QWidget()
        top_layout = QHBoxLayout(top_wrap)
        top_layout.setContentsMargins(16, 12, 16, 4)
        top_layout.setSpacing(0)
        self.toolbar_card = QFrame()
        self.toolbar_card.setObjectName("toolbarCard")
        tc_layout = QHBoxLayout(self.toolbar_card)
        tc_layout.setContentsMargins(6, 6, 6, 6)
        tc_layout.setSpacing(0)
        self.toolbar = QToolBar("Основные действия", self)
        self.toolbar.setObjectName("mainToolbar")
        self.toolbar.setMovable(False)
        self.toolbar.setFloatable(False)
        self.toolbar.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.toolbar.setIconSize(QSize(18, 18))
        self.toolbar.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        for act in (self.act_open_schema, self.act_open_project, self.act_save, self.act_save_as):
            self.toolbar.addAction(act)
        self.toolbar.addSeparator()
        self.toolbar.addAction(self.act_export)
        self.toolbar.addAction(self.act_import)
        self.toolbar.addAction(self.act_catalog)
        self.toolbar.addSeparator()
        self.toolbar.addAction(self.act_build)
        self.toolbar.addAction(self.act_install)
        self.toolbar.addAction(self.act_restore)
        self.toolbar.addSeparator()
        self.toolbar.addAction(self.act_theme)
        install_btn = self.toolbar.widgetForAction(self.act_install)
        if install_btn is not None:
            install_btn.setProperty("variant", "primary")
        theme_btn = self.toolbar.widgetForAction(self.act_theme)
        if theme_btn is not None:
            theme_btn.setProperty("variant", "ghost")
        tc_layout.addWidget(self.toolbar)
        top_layout.addWidget(self.toolbar_card)
        root.addWidget(top_wrap)

        # ---------------- body ----------------
        body_wrap = QWidget()
        body = QHBoxLayout(body_wrap)
        body.setContentsMargins(16, 8, 16, 10)
        body.setSpacing(16)
        root.addWidget(body_wrap, 1)

        # left: games card (radius xl)
        left = QFrame()
        left.setObjectName("leftPanel")
        self.left_panel = left
        left.setFixedWidth(316)
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(16, 16, 16, 16)
        left_layout.setSpacing(10)
        games_title = QLabel("Игры")
        games_title.setObjectName("panelTitle")
        left_layout.addWidget(games_title)
        games_hint = QLabel("Выберите игру или откройте .bin-файл схемы вручную.")
        games_hint.setWordWrap(True)
        games_hint.setObjectName("cardSub")
        left_layout.addWidget(games_hint)
        self.games_search = QLineEdit()
        self.games_search.setObjectName("cardSearch")
        self.games_search.setPlaceholderText("Поиск игры или App ID…")
        self.games_search.setClearButtonEnabled(True)
        self.games_search.textChanged.connect(self._filter_games)
        self._games_search_icon = self.games_search.addAction(
            make_icon("search", self._t["placeholder"], 16), QLineEdit.ActionPosition.LeadingPosition
        )
        left_layout.addWidget(self.games_search)
        self.games_list = QListWidget()
        self.games_list.setUniformItemSizes(False)
        self.games_list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.games_list.setFrameShape(QFrame.Shape.NoFrame)
        self.games_list.setIconSize(QSize(28, 28))
        self.games_list.setWordWrap(False)
        self.games_list.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.games_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.games_list.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.games_list.currentItemChanged.connect(self._on_game_selected)
        left_layout.addWidget(self.games_list, 1)
        games_buttons = QHBoxLayout()
        games_buttons.setSpacing(8)
        self.btn_open_schema = QPushButton("Открыть .bin…")
        self.btn_open_schema.setIconSize(QSize(16, 16))
        self.btn_open_schema.clicked.connect(self.open_schema_dialog)
        self.btn_refresh_games = QPushButton("Обновить")
        self.btn_refresh_games.setIconSize(QSize(16, 16))
        self.btn_refresh_games.setToolTip("Перечитать список игр и схем достижений Steam")
        self.btn_refresh_games.clicked.connect(self.refresh_games)
        games_buttons.addWidget(self.btn_open_schema, 1)
        games_buttons.addWidget(self.btn_refresh_games, 1)
        left_layout.addLayout(games_buttons)
        body.addWidget(left, 0)

        # right column
        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(0)
        body.addWidget(right, 1)

        # header card: dark ink surface (or hero/cover background) with game
        # logo, title and language selectors
        header = HeaderCard()
        header.setObjectName("gameHeaderCard")
        self.header_card = header
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(24, 18, 24, 18)
        header_layout.setSpacing(14)
        self.header_cover = QLabel("")
        self.header_cover.setObjectName("headerCover")
        self.header_cover.setFixedSize(44, 66)
        self.header_cover.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.header_cover.setVisible(False)
        header_layout.addWidget(self.header_cover, 0, Qt.AlignmentFlag.AlignVCenter)
        self.header_logo = QLabel("")
        self.header_logo.setObjectName("headerLogo")
        self.header_logo.setFixedHeight(48)
        self.header_logo.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.header_logo.setVisible(False)
        header_layout.addWidget(self.header_logo, 0, Qt.AlignmentFlag.AlignVCenter)
        title_box = QVBoxLayout()
        title_box.setSpacing(4)
        self.schema_label = QLabel("Игра не выбрана")
        self.schema_label.setObjectName("schemaTitle")
        self.schema_label.setWordWrap(True)
        self.schema_sub = QLabel("Выберите игру слева или нажмите «Открыть схему…», чтобы начать.")
        self.schema_sub.setObjectName("schemaSub")
        self.schema_sub.setWordWrap(True)
        title_box.addWidget(self.schema_label)
        title_box.addWidget(self.schema_sub)
        header_layout.addLayout(title_box, 1)

        lang_box = QHBoxLayout()
        lang_box.setSpacing(12)
        codes = [lang.code for lang in LANGUAGES]
        for caption_text, attr_name, default_code, tooltip in (
            (
                "Исходный язык",
                "lang_source",
                "english",
                "Язык оригинального текста в схеме (обычно english)",
            ),
            (
                "Язык перевода",
                "lang_target",
                "russian",
                "Язык, на который вы переводите. Русский (russian) поддерживается наравне с остальными.",
            ),
        ):
            column = QVBoxLayout()
            column.setSpacing(4)
            caption = QLabel(caption_text)
            caption.setObjectName("headerCaption")
            combo = QComboBox()
            combo.setObjectName("headerCombo")
            combo.setEditable(True)
            combo.setMinimumWidth(148)
            combo.setMaxVisibleItems(12)
            combo.setToolTip(tooltip)
            combo.addItems(codes)
            combo.currentTextChanged.connect(self._on_language_changed)
            combo.setCurrentText(default_code)
            setattr(self, attr_name, combo)
            column.addWidget(caption)
            column.addWidget(combo)
            lang_box.addLayout(column)
        header_layout.addLayout(lang_box)
        right_layout.addWidget(header)

        # filter bar (transparent row on page surface)
        filter_bar = QFrame()
        filter_bar.setObjectName("filterBar")
        self.filter_bar = filter_bar
        fb = QHBoxLayout(filter_bar)
        fb.setContentsMargins(4, 14, 4, 12)
        fb.setSpacing(12)
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("Поиск по названию, ID или тексту…")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.textChanged.connect(self.apply_filters)
        self._search_icon = self.search_edit.addAction(
            make_icon("search", self._t["placeholder"], 16), QLineEdit.ActionPosition.LeadingPosition
        )
        self.chk_untranslated = QCheckBox("Только непереведённые")
        self.chk_untranslated.toggled.connect(self.apply_filters)
        self.chk_changed = QCheckBox("Только изменённые")
        self.chk_changed.toggled.connect(self.apply_filters)
        self.stats_label = QLabel("")
        self.stats_label.setObjectName("statsLabel")
        fb.addWidget(self.search_edit, 1)
        fb.addWidget(self.chk_untranslated)
        fb.addWidget(self.chk_changed)
        fb.addWidget(self.stats_label)
        right_layout.addWidget(filter_bar)

        # content: table card + achievement card
        content = QSplitter(Qt.Orientation.Horizontal)
        content.setChildrenCollapsible(False)
        content.setHandleWidth(12)

        self.table_card = QFrame()
        self.table_card.setObjectName("tableCard")
        table_layout = QVBoxLayout(self.table_card)
        table_layout.setContentsMargins(10, 10, 10, 10)
        table_layout.setSpacing(0)
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(
            [
                "ID (API)",
                "Оригинал\nназвание",
                "Перевод\nназвание",
                "Оригинал\nописание",
                "Перевод\nописание",
                "Статус",
            ]
        )
        self.table.verticalHeader().setVisible(False)
        self.table.setShowGrid(False)
        self.table.setAlternatingRowColors(False)
        self.table.setFrameShape(QFrame.Shape.NoFrame)
        self.table.setIconSize(QSize(22, 22))
        self.table.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(
            QAbstractItemView.EditTrigger.DoubleClicked
            | QAbstractItemView.EditTrigger.EditKeyPressed
            | QAbstractItemView.EditTrigger.SelectedClicked
        )
        self.table.setWordWrap(False)
        header_view = self.table.horizontalHeader()
        header_view.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header_view.setStretchLastSection(True)
        header_view.setMinimumSectionSize(60)
        header_view.setFixedHeight(48)
        header_view.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        header_view.setHighlightSections(False)
        self._column_weights = (1.08, 0.9, 1.08, 0.95, 1.1, 1.38)
        self.table.setColumnWidth(COL_KEY, 200)
        self.table.setColumnWidth(COL_ORIG_TITLE, 160)
        self.table.setColumnWidth(COL_TR_TITLE, 190)
        self.table.setColumnWidth(COL_ORIG_DESC, 170)
        self.table.setColumnWidth(COL_TR_DESC, 200)
        self.table.setColumnWidth(COL_STATUS, 140)
        self.table.itemChanged.connect(self._on_item_changed)
        self.table.itemSelectionChanged.connect(self._on_selection_changed)
        self.table.setToolTip(
            "Двойной клик по колонкам «Перевод названия» и «Перевод описания» — редактирование. "
            "Пустой перевод не удаляет текст, уже записанный в схеме."
        )
        table_layout.addWidget(self.table)
        content.addWidget(self.table_card)

        # achievement card (radius xl)
        card_scroll = QScrollArea()
        card_scroll.setObjectName("cardScroll")
        card_scroll.setWidgetResizable(True)
        card_scroll.setMinimumWidth(310)
        card_scroll.setMaximumWidth(400)
        card_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        card_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.card_frame = QFrame()
        self.card_frame.setObjectName("cardFrame")
        card_layout = QVBoxLayout(self.card_frame)
        card_layout.setContentsMargins(20, 18, 20, 18)
        card_layout.setSpacing(6)

        self.card_heading = QLabel("Карточка достижения")
        self.card_heading.setObjectName("cardHeading")
        self.card_heading.setWordWrap(True)
        self.card_sub = QLabel("Выберите строку в таблице, чтобы увидеть оригинал и перевод.")
        self.card_sub.setObjectName("cardSub")
        self.card_sub.setWordWrap(True)
        self.card_sub.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.card_icon = QLabel("")
        self.card_icon.setObjectName("cardIcon")
        self.card_icon.setFixedSize(72, 72)
        self.card_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.card_icon.setProperty("hasIcon", "false")
        heading_row = QHBoxLayout()
        heading_row.setSpacing(12)
        heading_row.addWidget(self.card_icon, 0, Qt.AlignmentFlag.AlignTop)
        heading_box = QVBoxLayout()
        heading_box.setSpacing(4)
        heading_box.addWidget(self.card_heading)
        heading_box.addWidget(self.card_sub)
        heading_row.addLayout(heading_box, 1)
        card_layout.addLayout(heading_row)
        card_layout.addSpacing(10)

        def section_title(text: str, accent: bool = False) -> QLabel:
            lbl = QLabel(text)
            lbl.setObjectName("sectionTitleAccent" if accent else "sectionTitle")
            return lbl

        def caption(text: str) -> QLabel:
            lbl = QLabel(text)
            lbl.setObjectName("caption")
            lbl.setWordWrap(True)
            return lbl

        def value_label() -> QLabel:
            lbl = QLabel("")
            lbl.setObjectName("valueLabel")
            lbl.setWordWrap(True)
            lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            lbl.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
            return lbl

        self.card_orig_section = section_title("ОРИГИНАЛ")
        self.card_orig_title_caption = caption("Название · english")
        self.card_orig_title = value_label()
        self.card_orig_desc_caption = caption("Описание · english")
        self.card_orig_desc = value_label()
        self.card_tr_section = section_title("ПЕРЕВОД", accent=True)
        self.card_tr_title_caption = caption("Название · russian")
        self.card_tr_title = value_label()
        self.card_tr_desc_caption = caption("Описание · russian")
        self.card_tr_desc = value_label()
        self.card_status = QLabel("")
        self.card_status.setObjectName("cardStatus")
        self.card_status.setWordWrap(True)
        self.card_status.setProperty("state", "none")

        for widget in (
            self.card_orig_section,
            self.card_orig_title_caption,
            self.card_orig_title,
            self.card_orig_desc_caption,
            self.card_orig_desc,
        ):
            card_layout.addWidget(widget)
        card_layout.addSpacing(14)
        for widget in (
            self.card_tr_section,
            self.card_tr_title_caption,
            self.card_tr_title,
            self.card_tr_desc_caption,
            self.card_tr_desc,
        ):
            card_layout.addWidget(widget)
        card_layout.addSpacing(12)
        card_layout.addWidget(self.card_status)
        card_layout.addStretch(1)
        card_scroll.setWidget(self.card_frame)
        content.addWidget(card_scroll)
        content.setStretchFactor(0, 1)
        content.setStretchFactor(1, 0)
        content.setSizes([980, 380])
        right_layout.addWidget(content, 1)

        self.status_label = QLabel("Готово")
        self.statusBar().setSizeGripEnabled(False)
        self.statusBar().addWidget(self.status_label, 1)
        self.btn_settings = QPushButton("Настройки")
        self.btn_settings.setObjectName("statusLink")
        self.btn_settings.setIconSize(QSize(14, 14))
        self.btn_settings.setToolTip("Ключи Steam Web API и SteamGridDB, папка кэша обложек и иконок")
        self.btn_settings.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_settings.clicked.connect(self.open_settings_dialog)
        self.statusBar().addPermanentWidget(self.btn_settings)
        self.btn_about = QPushButton("О программе")
        self.btn_about.setObjectName("statusLink")
        self.btn_about.setIconSize(QSize(14, 14))
        self.btn_about.setToolTip("Сведения о программе и условиях работы")
        self.btn_about.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_about.clicked.connect(self.about_dialog)
        self.statusBar().addPermanentWidget(self.btn_about)

    # ==================================================================
    # theme & styling (AchLocalizer design system: light / dark)
    # ==================================================================
    def _update_icons(self) -> None:
        """Recolour all vector icons for the active theme."""
        t = self._t
        for act, name, color_key in getattr(self, "_action_icons", []):
            icon_name = name
            if name == "theme":
                icon_name = "moon" if self._theme_name == "light" else "sun"
                color_key = "muted"
            act.setIcon(make_icon(icon_name, t[color_key], 18))
        if hasattr(self, "btn_open_schema"):
            self.btn_open_schema.setIcon(make_icon("folder", t["text"], 16))
        if hasattr(self, "btn_refresh_games"):
            self.btn_refresh_games.setIcon(make_icon("refresh", t["text"], 16))
        if hasattr(self, "btn_about"):
            self.btn_about.setIcon(make_icon("info", t["muted"], 14))
        if hasattr(self, "btn_settings"):
            self.btn_settings.setIcon(make_icon("settings", t["muted"], 14))
        for attr in ("_games_search_icon", "_search_icon"):
            action = getattr(self, attr, None)
            if action is not None:
                action.setIcon(make_icon("search", t["placeholder"], 16))

    def _apply_styles(self) -> None:
        self.setStyleSheet(build_stylesheet(self._t))

    def _shadow(self, widget: QWidget) -> None:
        effect = QGraphicsDropShadowEffect(widget)
        effect.setBlurRadius(self._t["shadow_blur"])
        effect.setOffset(0, 4 if self._theme_name == "light" else 6)
        effect.setColor(QColor(0, 0, 0, self._t["shadow_alpha"]))
        widget.setGraphicsEffect(effect)

    def _apply_shadows(self) -> None:
        for widget in (self.toolbar_card, self.left_panel, self.header_card, self.table_card, self.card_frame):
            self._shadow(widget)

    @staticmethod
    def _repolish(widget: QWidget) -> None:
        style = widget.style()
        style.unpolish(widget)
        style.polish(widget)
        widget.update()

    def _update_theme_button(self) -> None:
        self.act_theme.setText("Светлая тема" if self._theme_name == "dark" else "Тёмная тема")

    def set_theme(self, name: str, *, persist: bool = True) -> None:
        """Switch between the light and dark AchLocalizer themes."""
        name = name if name in THEMES else "light"
        self._theme_name = name
        self._t = THEMES[name]
        if persist:
            try:
                self._settings.setValue("theme", name)
            except Exception:  # noqa: BLE001 - settings are best-effort
                pass
        self._apply_styles()
        self._apply_shadows()
        self._update_theme_button()
        self._update_icons()
        self.header_card.set_colors(self._t["header_bg"])
        self._repolish(self.card_status)
        if self.project is not None:
            row = self.table.currentRow()
            selected = self._row_keys[row] if 0 <= row < len(self._row_keys) else None
            self.fill_table()
            if selected:
                self.select_item(selected)
        if self.games:
            self._apply_game_list_icons()
        self._update_card()

    def toggle_theme(self) -> None:
        self.set_theme("dark" if self._theme_name == "light" else "light")

    # ==================================================================
    # artwork: game covers/logos/icons and achievement icons
    # ==================================================================
    def _librarycache_dir(self) -> Optional[str]:
        roots: list[str] = []
        if self.discovery is not None:
            roots.extend(self.discovery.steam_roots)
        if self.schema_path:
            # .../Steam/appcache/stats/UserGameStatsSchema_x.bin -> .../Steam
            appcache = os.path.dirname(os.path.dirname(os.path.abspath(self.schema_path)))
            root = os.path.dirname(appcache)
            if os.path.basename(appcache).lower() == "appcache":
                roots.append(root)
        for root in roots:
            candidate = os.path.join(root, "appcache", "librarycache")
            if os.path.isdir(candidate):
                return candidate
        return None

    def _game_icon_path(self, app_id: str) -> Optional[str]:
        app_id = str(app_id or "")
        if not app_id:
            return None
        if app_id not in self._game_icons:
            librarycache = self._librarycache_dir()
            local = find_local_game_art(app_id, librarycache) if librarycache else GameArtwork(app_id=app_id)
            cached = cached_game_art(app_id, self._artwork_root)
            path = local.icon or cached.icon
            self._game_icons[app_id] = path if path and os.path.isfile(path) else None
        return self._game_icons[app_id]

    def _game_item_icon(self, app_id: str) -> QIcon:
        path = self._game_icon_path(app_id)
        pixmap = _load_pixmap(path) if path else None
        if pixmap is not None:
            return QIcon(pixmap)
        return make_icon("gamepad", self._t["muted"], 28)

    def _apply_game_list_icons(self) -> None:
        for i in range(self.games_list.count()):
            item = self.games_list.item(i)
            game = item.data(Qt.ItemDataRole.UserRole)
            if isinstance(game, SteamGame):
                item.setIcon(self._game_item_icon(game.app_id))

    def _update_game_list_icon_for(self, app_id: str) -> None:
        for i in range(self.games_list.count()):
            item = self.games_list.item(i)
            game = item.data(Qt.ItemDataRole.UserRole)
            if isinstance(game, SteamGame) and game.app_id == str(app_id):
                item.setIcon(self._game_item_icon(app_id))
                break

    def _achievement_icon_path(self, api_name: str, icon_file: Optional[str], gray: bool = False) -> Optional[str]:
        if self.project is None or not api_name:
            return None
        app_id = str(self.project.app_id or "")
        meta = self._icon_meta if self._art_app_id == app_id else {}
        return achievement_icon_for(app_id, self._artwork_root, api_name, icon_file or "", gray=gray, meta=meta)

    def _best_achievement_icon_path(self, item: ProjectItem) -> Optional[str]:
        if not item.api_name:
            return None
        path = self._achievement_icon_path(item.api_name, item.icon, gray=False)
        if path is None and item.icon_gray:
            path = self._achievement_icon_path(item.api_name, item.icon_gray, gray=True)
        return path

    def _refresh_table_icons(self) -> None:
        if self.project is None:
            return
        self._updating = True
        self.table.blockSignals(True)
        try:
            for row, key in enumerate(self._row_keys):
                item = self.project.item_by_key(key)
                if item is None:
                    continue
                cell = self.table.item(row, COL_KEY)
                if cell is None:
                    continue
                path = self._best_achievement_icon_path(item)
                pixmap = _load_pixmap(path) if path else None
                cell.setIcon(QIcon(pixmap) if pixmap is not None else QIcon())
        finally:
            self.table.blockSignals(False)
            self._updating = False

    def _apply_game_art(self, art: Optional[GameArtwork]) -> None:
        self._current_art = art
        background = _load_pixmap(art.best_background() if art is not None else None)
        self.header_card.set_art(background)
        cover = _cover_pixmap(art.cover if art is not None else None, 44, 66, radius=8)
        if cover is not None:
            self.header_cover.setPixmap(cover)
            self.header_cover.setVisible(True)
        else:
            self.header_cover.clear()
            self.header_cover.setVisible(False)
        logo = _fit_pixmap(art.logo if art is not None else None, 200, 48)
        if logo is not None:
            self.header_logo.setPixmap(logo)
            self.header_logo.setVisible(True)
            # The logo replaces the textual title; App ID and path stay in the subtitle.
            self.schema_label.setVisible(False)
        else:
            self.header_logo.clear()
            self.header_logo.setVisible(False)
            self.schema_label.setVisible(True)

    def _start_artwork(self) -> None:
        """Load local artwork and (if keys are set) start background downloads."""
        self._artwork_seq += 1
        seq = self._artwork_seq
        if self.project is None:
            self._art_app_id = ""
            self._icon_meta = {}
            self._apply_game_art(None)
            return
        app_id = str(self.project.app_id or "")
        self._art_app_id = app_id
        self._icon_meta = load_achievement_icon_map(app_id, self._artwork_root)
        art = load_game_art(app_id, self._librarycache_dir(), self._artwork_root)
        self._apply_game_art(art)
        if art.icon:
            self._game_icons[app_id] = art.icon
            self._update_game_list_icon_for(app_id)
        self._refresh_table_icons()
        if not app_id:
            return
        if self._steam_api_key:
            if self._icon_meta:
                self._start_icon_download_batch(app_id, seq)
            else:
                threading.Thread(
                    target=self._worker_fetch_icon_meta, args=(app_id, self._steam_api_key, seq), daemon=True
                ).start()
        elif self._direct_cdn_icons:
            # No API key: modern schemas store hash file names that map directly
            # to public Steam CDN URLs (older schemas fall back to placeholders).
            self._start_cdn_icon_batch(app_id, seq)
        if self._sgdb_api_key and art.missing_wide_assets():
            threading.Thread(
                target=self._worker_fetch_sgdb, args=(app_id, self._sgdb_api_key, seq), daemon=True
            ).start()

    # ---- worker threads (never touch widgets; only emit signals) ----
    def _worker_fetch_icon_meta(self, app_id: str, api_key: str, seq: int) -> None:
        try:
            fetch_steam_schema_icons(app_id, api_key, self._artwork_root)
            self._art_signals.icons_meta_ready.emit(app_id, seq)
        except ArtworkError as exc:
            self._art_signals.error.emit(app_id, seq, str(exc))
        except Exception as exc:  # noqa: BLE001 - background task must not crash
            self._art_signals.error.emit(app_id, seq, f"Steam Web API: {exc}")

    def _worker_fetch_sgdb(self, app_id: str, api_key: str, seq: int) -> None:
        try:
            fetch_steamgriddb_art(app_id, api_key, self._artwork_root)
            self._art_signals.art_ready.emit(app_id, seq)
        except ArtworkError as exc:
            self._art_signals.error.emit(app_id, seq, str(exc))
        except Exception as exc:  # noqa: BLE001
            self._art_signals.error.emit(app_id, seq, f"SteamGridDB: {exc}")

    def _worker_download_icons(self, app_id: str, seq: int, queue: list[tuple[str, str]]) -> None:
        for api_name, url in queue:
            try:
                path = download_achievement_icon(app_id, self._artwork_root, url)
                self._art_signals.icon_ready.emit(app_id, seq, api_name, path)
            except Exception:  # noqa: BLE001 - one broken icon must not stop the batch
                self._art_signals.icon_ready.emit(app_id, seq, api_name, "")

    def _worker_download_cdn_icons(self, app_id: str, seq: int, queue: list[tuple[str, str]]) -> None:
        for api_name, icon_file in queue:
            try:
                path = download_direct_cdn_icon(app_id, self._artwork_root, icon_file)
                self._art_signals.icon_ready.emit(app_id, seq, api_name, path or "")
            except Exception:  # noqa: BLE001 - one broken icon must not stop the batch
                self._art_signals.icon_ready.emit(app_id, seq, api_name, "")

    @staticmethod
    def _cdn_icon_file_for(item: ProjectItem) -> Optional[str]:
        if item.icon and is_hash_icon_file(item.icon):
            return item.icon
        if item.icon_gray and is_hash_icon_file(item.icon_gray):
            return item.icon_gray
        return None

    def _start_cdn_icon_batch(self, app_id: str, seq: int) -> None:
        if self.project is None:
            return
        queue: list[tuple[str, str]] = []
        for item in self.project.achievements:
            if len(queue) >= 240:
                break
            if not item.api_name or self._best_achievement_icon_path(item) is not None:
                continue
            icon_file = self._cdn_icon_file_for(item)
            if not icon_file or (app_id, item.api_name) in self._pending_icon_downloads:
                continue
            self._pending_icon_downloads.add((app_id, item.api_name))
            queue.append((item.api_name, icon_file))
        if queue:
            workers = min(4, len(queue))
            for index in range(workers):
                chunk = queue[index::workers]
                threading.Thread(target=self._worker_download_cdn_icons, args=(app_id, seq, chunk), daemon=True).start()

    def _request_cdn_icon(self, app_id: str, api_name: str, icon_file: str) -> None:
        if (app_id, api_name) in self._pending_icon_downloads or not app_id:
            return
        self._pending_icon_downloads.add((app_id, api_name))
        threading.Thread(
            target=self._worker_download_cdn_icons, args=(app_id, self._artwork_seq, [(api_name, icon_file)]), daemon=True
        ).start()

    # ---- signal handlers (GUI thread) ----
    def _on_icons_meta_ready(self, app_id: str, seq: int) -> None:
        if seq != self._artwork_seq or app_id != self._art_app_id:
            return
        self._icon_meta = load_achievement_icon_map(app_id, self._artwork_root)
        self._refresh_table_icons()
        self._update_card()
        self._start_icon_download_batch(app_id, seq)

    def _start_icon_download_batch(self, app_id: str, seq: int) -> None:
        if self.project is None or not self._icon_meta:
            return
        queue: list[tuple[str, str]] = []
        for item in self.project.achievements:
            if len(queue) >= 240:
                break
            api_name = item.api_name
            if not api_name:
                continue
            entry = self._icon_meta.get(api_name)
            if not isinstance(entry, dict):
                continue
            url = entry.get("icon") or entry.get("icongray")
            if not url:
                continue
            if self._best_achievement_icon_path(item) is not None:
                continue
            if (app_id, api_name) in self._pending_icon_downloads:
                continue
            self._pending_icon_downloads.add((app_id, api_name))
            queue.append((api_name, url))
        if queue:
            # A few parallel downloads hide per-request CDN latency (51 Portal 2
            # icons take ~69 s sequentially, ~17 s with four workers).
            workers = min(4, len(queue))
            for index in range(workers):
                chunk = queue[index::workers]
                threading.Thread(target=self._worker_download_icons, args=(app_id, seq, chunk), daemon=True).start()

    def _request_icon(self, app_id: str, api_name: str, url: str) -> None:
        if (app_id, api_name) in self._pending_icon_downloads or not app_id:
            return
        self._pending_icon_downloads.add((app_id, api_name))
        threading.Thread(
            target=self._worker_download_icons, args=(app_id, self._artwork_seq, [(api_name, url)]), daemon=True
        ).start()

    def _on_icon_ready(self, app_id: str, seq: int, api_name: str, path: str) -> None:
        self._pending_icon_downloads.discard((app_id, api_name))
        if seq != self._artwork_seq or app_id != self._art_app_id or not path:
            return
        pixmap = _load_pixmap(path)
        if pixmap is None:
            return
        icon = QIcon(pixmap)
        for row in self._api_rows.get(api_name, []):
            cell = self.table.item(row, COL_KEY)
            if cell is not None:
                cell.setIcon(icon)
        selected = self._selected_item()
        if selected is not None and selected.api_name == api_name:
            self._set_card_icon(selected)

    def _on_art_ready(self, app_id: str, seq: int) -> None:
        if seq != self._artwork_seq or app_id != self._art_app_id:
            return
        art = load_game_art(app_id, self._librarycache_dir(), self._artwork_root)
        self._apply_game_art(art)
        if art.icon:
            self._game_icons[app_id] = art.icon
            self._update_game_list_icon_for(app_id)
        if self._current_art is not None and self._current_art.source:
            self._set_status(f"Обложки и значки загружены ({app_id})")

    def _on_art_error(self, app_id: str, seq: int, message: str) -> None:
        if seq != self._artwork_seq or app_id != self._art_app_id:
            return
        key = f"{app_id}:{message[:60]}"
        if key in self._art_errors_shown:
            return
        self._art_errors_shown.add(key)
        self._set_status("Арт и иконки: " + message)

    def _set_card_icon(self, item: Optional[ProjectItem]) -> None:
        if item is None or self.project is None:
            self.card_icon.setPixmap(QPixmap())
            self.card_icon.setProperty("hasIcon", "false")
            self._repolish(self.card_icon)
            return
        path = self._best_achievement_icon_path(item)
        pixmap = _cover_pixmap(path, 64, 64, radius=16) if path else None
        if pixmap is not None:
            self.card_icon.setPixmap(pixmap)
            self.card_icon.setProperty("hasIcon", "true")
        else:
            self.card_icon.setPixmap(make_icon("award", self._t["muted"], 36).pixmap(36, 36))
            self.card_icon.setProperty("hasIcon", "false")
            app_id = str(self.project.app_id or "")
            if item.api_name and app_id == self._art_app_id:
                entry = self._icon_meta.get(item.api_name)
                url = ""
                if isinstance(entry, dict):
                    url = entry.get("icon") or entry.get("icongray") or ""
                if url:
                    if (app_id, item.api_name) not in self._pending_icon_downloads:
                        self._request_icon(app_id, item.api_name, url)
                elif not self._steam_api_key and self._direct_cdn_icons:
                    icon_file = self._cdn_icon_file_for(item)
                    if icon_file and (app_id, item.api_name) not in self._pending_icon_downloads:
                        self._request_cdn_icon(app_id, item.api_name, icon_file)
        self._repolish(self.card_icon)

    def open_settings_dialog(self) -> None:
        try:
            autostart_before = bool(autostart_status().get("registered"))
        except Exception:  # noqa: BLE001 - registry may be unavailable
            autostart_before = False
        dialog = SettingsDialog(
            self,
            steam_api_key=self._steam_api_key,
            sgdb_api_key=self._sgdb_api_key,
            artwork_root=self._artwork_root,
            tokens=self._t,
            direct_cdn=self._direct_cdn_icons,
            guard_autostart=autostart_before,
            guard_force_offline=self._guard_force_offline,
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        steam_key, sgdb_key = dialog.values()
        direct_cdn = dialog.direct_cdn_enabled()
        guard_autostart = dialog.guard_autostart_enabled()
        guard_force_offline = dialog.guard_force_offline_enabled()
        changed = (
            (steam_key != self._steam_api_key)
            or (sgdb_key != self._sgdb_api_key)
            or (direct_cdn != self._direct_cdn_icons)
        )
        self._steam_api_key = steam_key
        self._sgdb_api_key = sgdb_key
        self._direct_cdn_icons = direct_cdn
        self._guard_force_offline = guard_force_offline
        try:
            self._settings.setValue("steam_api_key", steam_key)
            self._settings.setValue("steamgriddb_api_key", sgdb_key)
            self._settings.setValue("direct_cdn_icons", "true" if direct_cdn else "false")
            self._settings.setValue("guard_force_offline", "true" if guard_force_offline else "false")
        except Exception:  # noqa: BLE001
            pass
        guard_note = ""
        guard_error = ""
        try:
            if guard_autostart:
                res = install_autostart(force_offline=guard_force_offline)
                if res.get("ok"):
                    guard_note = "; автозапуск хранителя включён" + ("" if guard_force_offline else " (без форсированного офлайна)")
                else:
                    guard_error = "Не удалось включить автозапуск хранителя: " + str(res.get("error") or "неизвестная ошибка")
            elif autostart_before:
                res = remove_autostart()
                if res.get("ok"):
                    guard_note = "; автозапуск хранителя выключен"
                else:
                    guard_error = "Не удалось выключить автозапуск хранителя: " + str(res.get("error") or "неизвестная ошибка")
        except Exception as exc:  # noqa: BLE001
            guard_error = f"Ошибка настройки хранителя: {exc}"
        self._set_status("Настройки сохранены" + guard_note)
        if guard_error:
            self._error_box("Хранитель переводов", guard_error)
        if changed and self.project is not None:
            self._icon_meta = {}
            self._art_errors_shown.clear()
            self._start_artwork()

    # ==================================================================
    # small helpers
    # ==================================================================
    def _set_status(self, text: str) -> None:
        self.status_label.setText(text)

    def source_language(self) -> str:
        value = normalize_language(self.lang_source.currentText().strip()) or "english"
        return value

    def target_language(self) -> str:
        value = normalize_language(self.lang_target.currentText().strip()) or "russian"
        return value

    def _update_title(self) -> None:
        parts = [APP_NAME]
        if self.project is not None:
            name = self.project.gamename or f"App {self.project.app_id}"
            parts.append(f"{name} ({self.project.app_id})")
            if self.project_path:
                parts.append(os.path.basename(self.project_path))
        title = " — ".join(parts)
        if self.dirty:
            title = "● " + title
        self.setWindowTitle(title)

    def _update_ui_state(self) -> None:
        has_project = self.project is not None
        for act in (
            self.act_save,
            self.act_save_as,
            self.act_export,
            self.act_import,
            self.act_publish,
            self.act_import_current,
            self.act_catalog,
            self.act_build,
            self.act_install,
        ):
            act.setEnabled(has_project)
        self.act_restore.setEnabled(True)
        self._update_title()

    def _update_stats(self) -> None:
        if self.project is None:
            self.stats_label.setText("")
            return
        stats = self.project.stats()
        done = stats["fields_translated"] + stats["fields_same_as_source"]
        self.stats_label.setText(
            f"Переведено полей: {done} / {stats['fields_total']}  ·  изменено элементов: {stats['items_changed']}"
        )

    def _confirm_discard(self) -> bool:
        """Ask what to do with unsaved changes.  Returns False to cancel."""
        if not self.dirty:
            return True
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("Несохранённые изменения")
        box.setText("В проекте есть несохранённые изменения. Сохранить их перед продолжением?")
        save_btn = box.addButton("Сохранить", QMessageBox.ButtonRole.AcceptRole)
        discard_btn = box.addButton("Не сохранять", QMessageBox.ButtonRole.DestructiveRole)
        box.addButton("Отмена", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(save_btn)
        box.exec()
        clicked = box.clickedButton()
        if clicked is save_btn:
            return self.save_project()
        if clicked is discard_btn:
            self.dirty = False
            return True
        return False

    def _error_box(self, title: str, text: str, detail: str = "") -> None:
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Critical)
        box.setWindowTitle(title)
        box.setText(text)
        if detail:
            box.setDetailedText(detail)
        box.exec()

    def _info_box(self, title: str, text: str, detail: str = "") -> None:
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Information)
        box.setWindowTitle(title)
        box.setText(text)
        if detail:
            box.setDetailedText(detail)
        box.exec()

    # ==================================================================
    # Steam games list
    # ==================================================================
    def refresh_games(self) -> None:
        self._set_status("Поиск установленного Steam и схем достижений…")
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            roots = [self.steam_root] if self.steam_root else None
            self.discovery = SteamDiscovery(roots)
            self.games = self.discovery.scan(include_without_schema=True)
        except SteamNotFoundError as exc:
            self.discovery = None
            self.games = []
            self._set_status("Steam не найден. Откройте .bin-файл схемы вручную кнопкой «Открыть .bin…».")
        except Exception as exc:  # noqa: BLE001
            self.discovery = None
            self.games = []
            self._set_status(f"Не удалось прочитать список игр: {exc}")
        finally:
            QApplication.restoreOverrideCursor()
        self._fill_games_list()
        if self.games:
            with_schema = sum(1 for g in self.games if g.has_schema)
            self._set_status(
                f"Найдено игр со схемами: {with_schema} (всего в списке: {len(self.games)}). "
                "Выберите игру слева."
            )

    def _fill_games_list(self) -> None:
        selected_app = None
        current = self.games_list.currentItem()
        if current is not None:
            game = current.data(Qt.ItemDataRole.UserRole)
            if isinstance(game, SteamGame):
                selected_app = game.app_id
        self.games_list.blockSignals(True)
        self.games_list.clear()
        for game in self.games:
            if game.has_schema:
                label = game.display_name()
                if not game.likely_has_achievements and game.has_stats:
                    label += "  · без достижений"
                elif game.has_schema and not game.has_stats:
                    label += "  · нет статистики"
            else:
                label = game.display_name() + "  · схема ещё не загружена Steam"
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, game)
            if game.has_schema:
                item.setToolTip(
                    f"{game.name}\nApp ID: {game.app_id}\nСхема: {game.schema_path}\n"
                    f"Установлена: {'да' if game.installed else 'нет'}"
                )
            else:
                item.setToolTip(
                    f"{game.name}\nApp ID: {game.app_id}\nСхема достижений не найдена в appcache\\stats.\n"
                    "Запустите игру и Steam, чтобы Steam загрузил схему."
                )
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEnabled)
            item.setData(Qt.ItemDataRole.UserRole + 1, (game.name + " " + game.app_id + " " + game.gamename).casefold())
            self.games_list.addItem(item)
        self.games_list.blockSignals(False)
        if selected_app:
            for i in range(self.games_list.count()):
                it = self.games_list.item(i)
                g = it.data(Qt.ItemDataRole.UserRole)
                if isinstance(g, SteamGame) and g.app_id == selected_app:
                    self.games_list.setCurrentItem(it)
                    break
        self._apply_game_list_icons()
        self._filter_games(self.games_search.text())

    def _filter_games(self, text: str) -> None:
        needle = (text or "").strip().casefold()
        for i in range(self.games_list.count()):
            it = self.games_list.item(i)
            haystack = it.data(Qt.ItemDataRole.UserRole + 1) or ""
            it.setHidden(bool(needle) and needle not in haystack)

    def _on_game_selected(self, current: Optional[QListWidgetItem], _previous: Optional[QListWidgetItem]) -> None:
        if current is None:
            return
        game = current.data(Qt.ItemDataRole.UserRole)
        if not isinstance(game, SteamGame):
            return
        if not game.has_schema:
            self._set_status(
                f"{game.name} (App ID {game.app_id}): схема достижений ещё не загружена Steam — "
                "запустите игру, затем нажмите «Обновить список»."
            )
            return
        if self.schema_path and os.path.normcase(os.path.abspath(self.schema_path)) == os.path.normcase(
            os.path.abspath(game.schema_path or "")
        ) and self.project is not None:
            return
        self.load_schema(game.schema_path or "", app_id=game.app_id, game_name=game.name)

    # ==================================================================
    # loading schemas / projects
    # ==================================================================
    def load_schema(self, path: str, *, app_id: str = "", game_name: str = "", quiet: bool = False) -> bool:
        """Load a schema binary into a fresh project (languages from the combos)."""
        path = os.path.abspath(path)
        try:
            with open(path, "rb") as fh:
                data = fh.read()
            project = LocalizationProject.from_schema_bytes(
                data,
                source_language=self.source_language(),
                target_language=self.target_language(),
                path=path,
                app_id=app_id or None,
            )
        except Exception as exc:  # noqa: BLE001
            if not quiet:
                self._error_box(
                    "Не удалось открыть схему",
                    f"Файл {path} не удалось разобрать как бинарную схему достижений Steam.\n"
                    "Оригинальный файл не изменён.",
                    _decode_error_text(exc),
                )
            self._set_status(f"Ошибка открытия схемы: {exc}")
            return False
        self.project = project
        self.schema_path = path
        self.project_path = None
        self.dirty = False
        # Use the game name from the manifest only if the schema has none.
        if not self.project.gamename and game_name:
            self.project.gamename = game_name
        name = self.project.gamename or f"App {self.project.app_id}"
        self.schema_label.setText(f"{name}  —  App ID {self.project.app_id}")
        extra = f"{len(self.project.items)} эл."
        legacy = sum(1 for it in self.project.items if it.legacy)
        self.schema_sub.setText(
            f"App ID {self.project.app_id}  ·  {path}  ·  {extra}"
            + (f"  ·  legacy-полей: {legacy} (только чтение)" if legacy else "")
        )
        self.fill_table()
        self._update_ui_state()
        self._start_artwork()
        if not quiet:
            self._set_status(
                f"Загружено: {name} (App ID {self.project.app_id}) — достижений: "
                f"{len(self.project.achievements)}, групп: {len(self.project.groups)}. "
                "Двойной клик по колонкам перевода — редактирование."
            )
        return True

    def open_schema_dialog(self) -> None:
        if not self._confirm_discard():
            return
        start_dir = self.discovery.stats_dirs[0] if self.discovery and self.discovery.stats_dirs else ""
        path, _filter = QFileDialog.getOpenFileName(
            self,
            "Открыть схему достижений Steam",
            start_dir,
            "Схемы достижений (*.bin);;Все файлы (*.*)",
        )
        if path:
            self.load_schema(path)

    def open_project_dialog(self) -> None:
        if not self._confirm_discard():
            return
        path, _filter = QFileDialog.getOpenFileName(
            self, "Открыть проект локализации", "", "Проект AchLocalizer (*.json);;Все файлы (*.*)"
        )
        if path:
            self.load_project_dialog(path)

    def _resolve_original_for_project(self, project: LocalizationProject, project_path: str) -> Optional[str]:
        candidates: list[str] = []
        if project.schema_path:
            candidates.append(project.schema_path)
        base = os.path.dirname(os.path.abspath(project_path))
        if project.schema_filename:
            candidates.append(os.path.join(base, project.schema_filename))
        if project.app_id:
            candidates.append(os.path.join(base, f"UserGameStatsSchema_{project.app_id}.bin"))
        for cand in candidates:
            if cand and os.path.isfile(cand):
                return os.path.abspath(cand)
        if self.discovery is None:
            try:
                self.discovery = SteamDiscovery([self.steam_root] if self.steam_root else None)
                self.games = self.discovery.scan(include_without_schema=True)
                self._fill_games_list()
            except Exception:  # noqa: BLE001
                self.discovery = None
        if self.discovery is not None and project.app_id:
            game = self.discovery.find_game(project.app_id)
            if game is not None and game.schema_path and os.path.isfile(game.schema_path):
                return game.schema_path
        return None

    def load_project_dialog(self, path: str) -> bool:
        """Load a project JSON; asks the user for the original schema if needed."""
        try:
            project = LocalizationProject.load(path)
        except Exception as exc:  # noqa: BLE001
            self._error_box("Не удалось открыть проект", f"Файл {path} не является корректным проектом.", _decode_error_text(exc))
            return False
        schema_path = self._resolve_original_for_project(project, path)
        if not schema_path:
            self._info_box(
                "Нужна исходная схема",
                "Не удалось автоматически найти исходный .bin-файл схемы для этого проекта.\n"
                "Укажите его вручную в следующем окне.",
            )
            schema_path, _ = QFileDialog.getOpenFileName(
                self,
                f"Укажите схему UserGameStatsSchema_{project.app_id}.bin для проекта",
                "",
                "Схемы достижений (*.bin);;Все файлы (*.*)",
            )
            if not schema_path:
                return False
        try:
            with open(schema_path, "rb") as fh:
                original = fh.read()
        except OSError as exc:
            self._error_box("Не удалось прочитать схему", str(exc))
            return False
        try:
            checks = project.check_against_schema(original)
        except Exception as exc:  # noqa: BLE001
            self._error_box("Схема не подходит к проекту", _decode_error_text(exc))
            return False
        if not checks.get("schema_ok", False):
            self._error_box("Схема повреждена", f"Файл {schema_path} не разбирается: {checks.get('schema_error', '')}")
            return False
        if not checks.get("app_id_matches", True):
            try:
                schema_app_id = SteamSchema(parse_kv_binary(original)).app_id
            except Exception:  # noqa: BLE001
                schema_app_id = "?"
            self._error_box(
                "Другая игра",
                f"Проект относится к App ID {project.app_id}, а выбранная схема — к App ID {schema_app_id}. "
                "Выберите правильный файл схемы.",
            )
            return False
        warnings: list[str] = []
        if checks.get("schema_changed_since_extraction"):
            warnings.append("Схема изменилась после извлечения проекта (SHA-256 отличается).")
        if checks.get("missing_in_schema"):
            warnings.append(f"В схеме нет элементов проекта: {', '.join(checks['missing_in_schema'][:5])}")
        if checks.get("not_in_project"):
            warnings.append(f"В схеме есть новые элементы, не входящие в проект: {', '.join(checks['not_in_project'][:5])}")
        if checks.get("original_mismatches"):
            warnings.append(f"Оригинальный текст отличается в {len(checks['original_mismatches'])} полях (перевод применяется по ID).")
        self.project = project
        self.project_path = os.path.abspath(path)
        self.schema_path = os.path.abspath(schema_path)
        self.project.schema_path = self.schema_path
        self.dirty = False
        self._loading_controls = True
        self.lang_source.setCurrentText(project.source_language)
        self.lang_target.setCurrentText(project.target_language)
        self._loading_controls = False
        name = project.gamename or f"App {project.app_id}"
        self.schema_label.setText(f"{name}  —  App ID {project.app_id}")
        self.schema_sub.setText(f"App ID {project.app_id}  ·  {self.schema_path}  ·  проект: {self.project_path}")
        self.fill_table()
        self._update_ui_state()
        self._start_artwork()
        self._set_status(
            f"Проект загружен: {os.path.basename(self.project_path)} ({len(project.items)} эл., "
            f"язык перевода: {project.target_language})"
        )
        for warning in warnings:
            self._set_status(warning)
        if warnings:
            self._info_box("Проект загружен с замечаниями", "\n".join(warnings))
        return True

    # ==================================================================
    # table
    # ==================================================================
    def _status_text(self, item: ProjectItem) -> str:
        base = STATUS_RU.get(item.status, item.status)
        if item.changed:
            base += " · изменено"
        return base

    def _style_translation_cell(self, cell: QTableWidgetItem, state: FieldState) -> None:
        t = self._t
        if state.legacy:
            cell.setBackground(QColor(t["legacy_bg"]))
            cell.setForeground(QColor(t["legacy_text"]))
            cell.setToolTip("Поле хранится в схеме как обычная строка (legacy) — перевод только для чтения.")
            return
        if not state.translation.strip():
            cell.setBackground(QColor(t["missing_bg"]))
            cell.setForeground(QColor(t["missing_text"]))
            cell.setToolTip("Перевода нет. Двойной клик — ввести перевод. Пустой перевод не стирает текст из схемы.")
        elif state.changed:
            cell.setBackground(QColor(t["changed_bg"]))
            cell.setForeground(QColor(t["changed_text"]))
            cell.setToolTip("Перевод изменён по сравнению с текстом в схеме. Двойной клик — редактировать.")
        else:
            cell.setBackground(QColor(t["tr_bg"]))
            cell.setForeground(QColor(t["tr_text"]))
            cell.setToolTip("Перевод уже присутствует в схеме. Двойной клик — редактировать.")

    def _style_status_cell(self, cell: QTableWidgetItem, item: ProjectItem) -> None:
        t = self._t
        if item.changed:
            background = t["status_changed_bg"]
        else:
            background = {
                "complete": t["status_complete_bg"],
                "partial": t["status_partial_bg"],
                "untranslated": t["status_untranslated_bg"],
            }.get(item.status, t["status_unsupported_bg"])
        cell.setBackground(QColor(background))
        cell.setForeground(QColor(t["status_text"]))
        font = QFont("Montserrat")
        font.setPixelSize(12)
        font.setWeight(QFont.Weight.DemiBold)
        cell.setFont(font)

    def fill_table(self) -> None:
        self._updating = True
        self.table.blockSignals(True)
        t = self._t
        try:
            self.table.clearContents()
            self._row_keys = []
            self._api_rows = {}
            if self.project is None:
                self.table.setRowCount(0)
                return
            items = self.project.items
            self.table.setRowCount(len(items))
            id_font = self._mono_font(self.table.font())
            for row, item in enumerate(items):
                self._row_keys.append(item.key)
                key_cell = QTableWidgetItem(item.key)
                key_cell.setFlags(Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsEnabled)
                key_cell.setBackground(QColor(t["id_bg"]))
                key_cell.setForeground(QColor(t["id_text"]))
                key_cell.setFont(id_font)
                key_cell.setToolTip(
                    f"ID: {item.key}\nПуть в схеме: {item.internal_id}"
                    + (f"\nAPI Name: {item.api_name}" if item.api_name and item.api_name != item.key else "")
                )
                if item.api_name:
                    self._api_rows.setdefault(item.api_name, []).append(row)
                icon_path = self._best_achievement_icon_path(item)
                icon_pixmap = _load_pixmap(icon_path) if icon_path else None
                if icon_pixmap is not None:
                    key_cell.setIcon(QIcon(icon_pixmap))
                self.table.setItem(row, COL_KEY, key_cell)

                # original title
                ot = QTableWidgetItem(item.title.original)
                ot.setFlags(Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsEnabled)
                ot.setBackground(QColor(t["orig_bg"]))
                ot.setForeground(QColor(t["orig_text"]))
                ot.setToolTip(item.title.original)
                self.table.setItem(row, COL_ORIG_TITLE, ot)

                # translation title (editable)
                tt = QTableWidgetItem(item.title.translation)
                tt.setToolTip(item.title.translation)
                if item.title.translatable:
                    tt.setFlags(Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsEditable)
                else:
                    tt.setFlags(Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsEnabled)
                self._style_translation_cell(tt, item.title)
                self.table.setItem(row, COL_TR_TITLE, tt)

                # original description
                desc_state = item.desc
                od = QTableWidgetItem(desc_state.original if desc_state is not None else "")
                od.setFlags(Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsEnabled)
                od.setBackground(QColor(t["orig_bg"]))
                od.setForeground(QColor(t["orig_text"]))
                od.setToolTip(desc_state.original if desc_state is not None else "У группы нет описания")
                self.table.setItem(row, COL_ORIG_DESC, od)

                # translation description (editable)
                td = QTableWidgetItem(desc_state.translation if desc_state is not None else "")
                if desc_state is not None and desc_state.translatable:
                    td.setFlags(Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsEditable)
                    td.setToolTip(desc_state.translation)
                    self._style_translation_cell(td, desc_state)
                else:
                    td.setFlags(Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsEnabled)
                    td.setBackground(QColor(t["legacy_bg"]))
                    td.setForeground(QColor(t["legacy_text"]))
                    td.setToolTip("У группы нет описания" if desc_state is None else "legacy — только чтение")
                self.table.setItem(row, COL_TR_DESC, td)

                st = QTableWidgetItem(self._status_text(item))
                st.setFlags(Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsEnabled)
                self._style_status_cell(st, item)
                self.table.setItem(row, COL_STATUS, st)
                self.table.setRowHeight(row, 40)
        finally:
            self.table.blockSignals(False)
            self._updating = False
        self._fit_columns()
        self._update_stats()
        self.apply_filters()
        self._on_selection_changed()

    def _fit_columns(self) -> None:
        """Distribute the table width between columns proportionally."""
        if not hasattr(self, "table"):
            return
        width = self.table.viewport().width()
        if width < 300:
            return
        weights = self._column_weights
        total = sum(weights)
        usable = int(width * (total - weights[-1]) / total)
        used = 0
        for col in range(len(weights) - 1):
            w = max(60, int(usable * weights[col] / sum(weights[:-1])))
            self.table.setColumnWidth(col, w)
            used += w
        self.table.setColumnWidth(len(weights) - 1, max(70, width - used - 2))

    def resizeEvent(self, event: Any) -> None:  # noqa: N802 - Qt API name
        super().resizeEvent(event)
        self._fit_columns()

    def showEvent(self, event: Any) -> None:  # noqa: N802 - Qt API name
        super().showEvent(event)
        # Layout is final only after the first show; fit columns once it is.
        QTimer.singleShot(0, self._fit_columns)

    @staticmethod
    def _mono_font(_base: QFont) -> QFont:
        font = QFont("Consolas")
        font.setStyleHint(QFont.StyleHint.Monospace)
        font.setPixelSize(12)
        font.setWeight(QFont.Weight.Medium)
        return font

    def apply_filters(self, *_args: Any) -> None:
        if self.project is None:
            return
        needle = self.search_edit.text().strip().casefold()
        only_untranslated = self.chk_untranslated.isChecked()
        only_changed = self.chk_changed.isChecked()
        for row, key in enumerate(self._row_keys):
            item = self.project.item_by_key(key)
            if item is None:
                self.table.setRowHidden(row, True)
                continue
            visible = True
            if needle:
                haystack_parts = [
                    item.key,
                    item.api_name,
                    item.internal_id,
                    item.title.original,
                    item.title.translation,
                    item.desc.original if item.desc else "",
                    item.desc.translation if item.desc else "",
                ]
                haystack = "\n".join(haystack_parts).casefold()
                if needle not in haystack:
                    visible = False
            if visible and only_untranslated:
                if item.status not in ("untranslated", "partial"):
                    visible = False
            if visible and only_changed:
                if not item.changed:
                    visible = False
            self.table.setRowHidden(row, not visible)

    def _on_item_changed(self, cell: QTableWidgetItem) -> None:
        if self._updating or self.project is None:
            return
        row = cell.row()
        col = cell.column()
        if row < 0 or row >= len(self._row_keys):
            return
        if col not in (COL_TR_TITLE, COL_TR_DESC):
            return
        key = self._row_keys[row]
        item = self.project.item_by_key(key)
        if item is None:
            return
        field_name = "title" if col == COL_TR_TITLE else "description"
        state = item.get_field(field_name)
        if state is None or not state.translatable:
            # Should not be editable; restore visual text.
            self._updating = True
            try:
                self.table.blockSignals(True)
                cell.setText(state.translation if state is not None else "")
            finally:
                self.table.blockSignals(False)
                self._updating = False
            return
        new_text = cell.text()
        if new_text == state.translation:
            return
        state.translation = new_text
        self.dirty = True
        self._update_title()
        self._updating = True
        try:
            self.table.blockSignals(True)
            cell.setData(Qt.ItemDataRole.ToolTipRole, new_text or "Перевода нет")
            self._style_translation_cell(cell, state)
            st_cell = self.table.item(row, COL_STATUS)
            if st_cell is not None:
                st_cell.setText(self._status_text(item))
                self._style_status_cell(st_cell, item)
        finally:
            self.table.blockSignals(False)
            self._updating = False
        self._update_stats()
        self._update_card()
        self.apply_filters()

    def _selected_item(self) -> Optional[ProjectItem]:
        if self.project is None:
            return None
        row = self.table.currentRow()
        if row < 0 or row >= len(self._row_keys):
            return None
        return self.project.item_by_key(self._row_keys[row])

    def _on_selection_changed(self) -> None:
        self._update_card()

    def select_item(self, key: str) -> bool:
        """Select the row for an item key (used by tests and search helpers)."""
        if key not in self._row_keys:
            return False
        row = self._row_keys.index(key)
        if self.table.isRowHidden(row):
            return False
        self.table.selectRow(row)
        self.table.scrollToItem(self.table.item(row, COL_KEY))
        return True

    # ==================================================================
    # card
    # ==================================================================
    def _update_card(self) -> None:
        item = self._selected_item()
        if item is None or self.project is None:
            self.card_heading.setText("Карточка достижения")
            self.card_sub.setText("Выберите строку в таблице, чтобы увидеть оригинал и перевод.")
            self.card_orig_section.setText("ОРИГИНАЛ")
            self.card_tr_section.setText("ПЕРЕВОД")
            self.card_orig_title_caption.setText("Название")
            self.card_orig_desc_caption.setText("Описание")
            self.card_tr_title_caption.setText("Название")
            self.card_tr_desc_caption.setText("Описание")
            for lbl in (
                self.card_orig_title,
                self.card_orig_desc,
                self.card_tr_title,
                self.card_tr_desc,
                self.card_status,
            ):
                lbl.setText("")
            self.card_status.setProperty("state", "none")
            self._repolish(self.card_status)
            self._set_card_icon(None)
            return
        src = self.project.source_language.upper()
        tgt = self.project.target_language.upper()
        self.card_orig_section.setText(f"ОРИГИНАЛ ({src})")
        self.card_tr_section.setText(f"ПЕРЕВОД ({tgt})")
        self.card_orig_title_caption.setText(f"Название · {self.project.source_language}")
        self.card_tr_title_caption.setText(f"Название · {self.project.target_language}")
        self.card_orig_desc_caption.setText(f"Описание · {self.project.source_language}")
        self.card_tr_desc_caption.setText(f"Описание · {self.project.target_language}")

        heading = item.title.translation.strip() or item.title.original.strip() or item.key
        self.card_heading.setText(heading)
        meta_parts = [f"ID: {item.key}", f"путь: {item.internal_id}"]
        if item.api_name and item.api_name != item.key:
            meta_parts.append(f"API: {item.api_name}")
        if item.kind == "group":
            meta_parts.append("группа достижений")
        if item.hidden:
            meta_parts.append("скрытое достижение")
        self.card_sub.setText("  ·  ".join(meta_parts))

        self.card_orig_title.setText(item.title.original or "—")
        self.card_orig_desc.setText((item.desc.original if item.desc is not None else "") or "—")
        if item.title.translatable:
            self.card_tr_title.setText(item.title.translation or "— (перевод не задан)")
        else:
            self.card_tr_title.setText("legacy-строка: перевод только для чтения")
        desc_state = item.desc
        if desc_state is None:
            self.card_tr_desc.setText("—")
        elif not desc_state.translatable:
            self.card_tr_desc.setText("legacy-строка: перевод только для чтения")
        else:
            self.card_tr_desc.setText(desc_state.translation or "— (перевод не задан)")

        status_parts = [STATUS_RU.get(item.status, item.status)]
        if item.changed:
            status_parts.append("изменено (не совпадает с текстом схемы)")
        field_status_ru = {
            "translated": "переведено",
            "untranslated": "не переведено",
            "same_as_source": "совпадает с оригиналом",
            "unsupported": "legacy, только чтение",
        }
        parts_detail = []
        for caption_text, state in (
            ("название", item.title),
            ("описание", item.desc),
        ):
            if state is None:
                continue
            parts_detail.append(f"{caption_text}: {field_status_ru.get(state.status, state.status)}")
        self.card_status.setText("Статус: " + "; ".join(status_parts) + "  (" + ", ".join(parts_detail) + ")")
        state_name = "changed" if item.changed else item.status
        self.card_status.setProperty("state", state_name)
        self._repolish(self.card_status)
        self._set_card_icon(item)

    # ==================================================================
    # languages
    # ==================================================================
    def _on_language_changed(self, _text: str) -> None:
        if self._loading_controls:
            return
        if self.project is None:
            return
        # Languages changed while a project is open: re-extract from the schema.
        if self.schema_path and os.path.isfile(self.schema_path):
            if self.dirty:
                box = QMessageBox(self)
                box.setIcon(QMessageBox.Icon.Question)
                box.setWindowTitle("Сменить языки?")
                box.setText(
                    "Смена языков перечитает схему и сбросит несохранённые правки в таблице.\nПродолжить?"
                )
                box.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
                box.setDefaultButton(QMessageBox.StandardButton.No)
                if box.exec() != QMessageBox.StandardButton.Yes:
                    return
            # Defer to avoid re-entrancy from the combo signal.
            QTimer.singleShot(0, lambda: self.load_schema(self.schema_path or "", quiet=False))

    # ==================================================================
    # save / export / import
    # ==================================================================
    def save_project(self) -> bool:
        if self.project is None:
            return False
        if not self.project_path:
            return self.save_project_as()
        return self.save_project_to(self.project_path)

    def save_project_to(self, path: str) -> bool:
        if self.project is None:
            return False
        try:
            self.project.save(path)
        except Exception as exc:  # noqa: BLE001
            self._error_box("Не удалось сохранить проект", f"Ошибка записи {path}:\n{exc}")
            return False
        self.project_path = os.path.abspath(path)
        self.dirty = False
        self._update_title()
        self._set_status(f"Проект сохранён: {self.project_path}")
        return True

    def save_project_as(self) -> bool:
        if self.project is None:
            return False
        default = f"{self.project.app_id}_{self.project.gamename or 'game'}_{self.project.target_language}.json"
        default = "".join(ch if ch not in '<>:"/\\|?*' else "_" for ch in default)
        path, _filter = QFileDialog.getSaveFileName(
            self, "Сохранить проект локализации", default, "Проект AchLocalizer (*.json)"
        )
        if not path:
            return False
        if not path.lower().endswith(".json"):
            path += ".json"
        return self.save_project_to(path)

    def export_to(self, path: str, layout: str = "flat") -> str:
        """Export the current project to CSV/JSON/YAML; returns the format used."""
        if self.project is None:
            raise RuntimeError("Проект не открыт")
        return export_document(self.project, path, layout=layout)

    def export_dialog(self) -> None:
        if self.project is None:
            return
        default = f"{self.project.app_id}_{self.project.gamename or 'game'}_{self.project.target_language}.csv"
        default = "".join(ch if ch not in '<>:"/\\|?*' else "_" for ch in default)
        filters = [
            "CSV — по строке на поле (для переводчиков) (*.csv)",
            "CSV — по строке на достижение (*.csv)",
            "JSON — проект/обмен (*.json)",
            "YAML — обмен (*.yaml *.yml)",
        ]
        path, selected = QFileDialog.getSaveFileName(self, "Экспорт переводов", default, ";;".join(filters))
        if not path:
            return
        layout = "flat"
        if selected == filters[1]:
            layout = "wide"
        if selected == filters[2] and not path.lower().endswith(".json"):
            path += ".json"
        if selected == filters[3]:
            if not path.lower().endswith((".yaml", ".yml")):
                path += ".yaml"
        if not os.path.splitext(path)[1]:
            path += ".csv"
        try:
            used = self.export_to(path, layout=layout)
        except Exception as exc:  # noqa: BLE001
            self._error_box("Не удалось экспортировать", f"Ошибка экспорта в {path}:", _decode_error_text(exc))
            return
        self._set_status(f"Экспортировано: {path} ({used})")
        self._info_box("Экспорт выполнен", f"Файл сохранён:\n{path}\n\nФормат: {used}")

    def import_from(self, path: str, *, dry_run: bool = False) -> Any:
        """Import translations from a file into the current project (no dialogs)."""
        if self.project is None:
            raise RuntimeError("Проект не открыт")
        report = self.project.import_file(path, dry_run=dry_run)
        if report.applied and not dry_run:
            self.dirty = True
            selected = self.table.currentRow()
            self.fill_table()
            if 0 <= selected < self.table.rowCount():
                self.table.selectRow(selected)
            self._update_title()
        return report

    def import_dialog(self) -> None:
        if self.project is None:
            return
        path, _filter = QFileDialog.getOpenFileName(
            self,
            "Импорт переводов",
            "",
            "Переводы (*.csv *.tsv *.txt *.json *.yaml *.yml);;Все файлы (*.*)",
        )
        if not path:
            return
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            report = self.import_from(path)
        except Exception as exc:  # noqa: BLE001
            QApplication.restoreOverrideCursor()
            self._error_box("Не удалось импортировать", f"Файл {path} не удалось разобрать как таблицу переводов.", _decode_error_text(exc))
            return
        finally:
            if QApplication.overrideCursor() is not None:
                QApplication.restoreOverrideCursor()
        r = report.to_dict()
        lines = [
            "Импорт переводов завершён." if report.ok else "Импорт переводов НЕ выполнен.",
            f"Формат: {r['format']} ({r['encoding'] or '—'})",
            f"Применено: {r['applied']}, без изменений: {r['unchanged']}, пустых (не перезаписывают): {r['skipped_empty']}, "
            f"legacy: {r['skipped_unsupported']}",
            f"Неизвестных ID: {len(r['unknown'])}, конфликтов: {len(r['conflicts'])}, "
            f"дубликатов: {r['duplicates_identical']}, расхождений оригинала: {len(r['original_mismatches'])}",
        ]
        for err in r["errors"]:
            lines.append("Ошибка: " + err)
        for warn in r["warnings"][:8]:
            lines.append("Предупреждение: " + warn)
        for unknown in r["unknown"][:8]:
            lines.append(f"Неизвестный ID (строка {unknown['row']}): {unknown['key'] or unknown['api_name'] or unknown['internal_id']} [{unknown['reason']}]")
        for conflict in r["conflicts"][:8]:
            lines.append(f"Конфликт (строка {conflict['row']}): {conflict['key']}/{conflict['field']} — оставлено «{conflict['kept']}»")
        has_issues = bool(r["unknown"] or r["conflicts"] or r["original_mismatches"] or not report.ok)
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning if has_issues else QMessageBox.Icon.Information)
        box.setWindowTitle("Импорт переводов")
        box.setText("\n".join(lines[:8]))
        if len(lines) > 8:
            box.setDetailedText("\n".join(lines[8:]))
        box.exec()
        self._set_status(
            f"Импорт: применено {r['applied']}, без изменений {r['unchanged']}, пустых {r['skipped_empty']}, "
            f"неизвестных {len(r['unknown'])}, конфликтов {len(r['conflicts'])}"
        )

    # ==================================================================
    # build / install / restore
    # ==================================================================
    def _read_original_bytes(self) -> bytes:
        if not self.schema_path or not os.path.isfile(self.schema_path):
            raise RuntimeError("Исходная схема не найдена")
        with open(self.schema_path, "rb") as fh:
            return fh.read()

    def build_current(self, *, allow_legacy_conversion: bool = False) -> tuple[Optional[bytes], dict]:
        """Build the current project against its original schema (no dialogs)."""
        if self.project is None:
            raise RuntimeError("Проект не открыт")
        original = self._read_original_bytes()
        result, report = self.project.build_with_report(original, allow_legacy_conversion=allow_legacy_conversion)
        return (result.data if result.ok else None), report

    def build_to_path(self, path: str, *, allow_legacy_conversion: bool = False) -> dict:
        """Build and write to a separate file, then re-read and verify (no dialogs)."""
        data, report = self.build_current(allow_legacy_conversion=allow_legacy_conversion)
        out: dict[str, Any] = {"ok": False, "report": report, "output": None, "verification": None, "errors": []}
        if data is None:
            out["errors"] = list(report.get("errors", []))
            return out
        if self.schema_path and os.path.normcase(os.path.abspath(path)) == os.path.normcase(os.path.abspath(self.schema_path)):
            out["errors"].append("Нельзя перезаписать исходный файл через «Собрать в файл» — используйте «Установить в Steam».")
            return out
        try:
            atomic_write(path, data)
            with open(path, "rb") as fh:
                actual = fh.read()
            verification: dict[str, Any] = {
                "bytes_equal": actual == data,
                "size": len(actual),
                "sha256": __import__("hashlib").sha256(actual).hexdigest(),
                "parses": False,
            }
            try:
                schema = SteamSchema(parse_kv_binary(actual), path=path)
                verification["parses"] = True
                verification["achievements"] = len(schema.achievements)
            except Exception as exc:  # noqa: BLE001
                verification["error"] = str(exc)
            out["output"] = os.path.abspath(path)
            out["verification"] = verification
            out["ok"] = bool(verification["bytes_equal"] and verification["parses"])
            if not out["ok"]:
                out["errors"].append("Записанный файл не прошёл проверку перечитыванием")
        except Exception as exc:  # noqa: BLE001
            out["errors"].append(f"Не удалось записать файл: {exc}")
        return out

    def _adopt_installed_schema(self) -> None:
        """Re-read the installed schema so the project baseline matches the file."""
        if self.project is None or not self.schema_path:
            return
        try:
            with open(self.schema_path, "rb") as fh:
                installed_bytes = fh.read()
            new_project = LocalizationProject.from_schema_bytes(
                installed_bytes,
                source_language=self.project.source_language,
                target_language=self.project.target_language,
                path=self.schema_path,
                app_id=self.project.app_id,
            )
            self.project = new_project
            self.dirty = False
            self.fill_table()
            self._start_artwork()
            if self.project_path:
                try:
                    self.project.save(self.project_path)
                except OSError:
                    pass
            self._update_ui_state()
        except Exception:  # noqa: BLE001 - installation itself already verified
            traceback.print_exc()

    def install_current(self) -> dict:
        """Build and install into the current schema path with backup + verification."""
        if self.project is None:
            raise RuntimeError("Проект не открыт")
        if not self.schema_path:
            raise RuntimeError("Исходная схема не найдена")
        data, report = self.build_current()
        out: dict[str, Any] = {"ok": False, "build": report, "install": None}
        if data is None:
            return out
        app_id = self.project.app_id
        try:
            original_bytes = self._read_original_bytes()
        except Exception:  # noqa: BLE001
            original_bytes = None
        installed = install_schema(data, self.schema_path, app_id, self.backup_root)
        out["install"] = installed
        out["ok"] = bool(installed.get("ok"))
        if out["ok"]:
            try:
                out["registered"] = register_installed(
                    app_id, data, self.schema_path, source=self.project_path or "",
                    original_bytes=original_bytes,
                    target_language=self.project.target_language,
                    source_language=self.project.source_language,
                )
            except (OSError, ValueError):
                out["registered"] = None
            self._adopt_installed_schema()
        return out

    def auto_install_current(
        self,
        *,
        relaunch: bool = True,
        offline: bool = False,
        guard_seconds: float = 30.0,
        shutdown_timeout: float = 45.0,
        launch_timeout: float = 30.0,
        reapply_attempts: int = 3,
        progress: Any = None,
    ) -> dict:
        """Build and run the full automatic install (close Steam → install → relaunch → guard).

        By default Steam is restarted online and the persistent guard protects the
        translation; ``offline=True`` enables WantsOfflineMode=1 and starts Steam
        with ``-offlinemode``.
        """
        if self.project is None:
            raise RuntimeError("Проект не открыт")
        if not self.schema_path:
            raise RuntimeError("Исходная схема не найдена")
        data, report = self.build_current()
        app_id = self.project.app_id
        out: dict[str, Any] = {"ok": False, "build": report, "auto": None}
        if data is None:
            return out
        try:
            original_bytes = self._read_original_bytes()
        except Exception:  # noqa: BLE001
            original_bytes = None
        steam_root = self.discovery.primary_root if self.discovery is not None else None
        auto = auto_install(
            data,
            self.schema_path,
            app_id,
            backup_root=self.backup_root,
            steam_root=steam_root,
            relaunch=relaunch,
            offline=offline,
            guard_seconds=guard_seconds,
            shutdown_timeout=shutdown_timeout,
            launch_timeout=launch_timeout,
            reapply_attempts=reapply_attempts,
            progress=progress,
        )
        out["auto"] = auto
        out["ok"] = bool(auto.get("ok"))
        if out["ok"]:
            try:
                out["registered"] = register_installed(
                    app_id, data, self.schema_path, source=self.project_path or "",
                    original_bytes=original_bytes,
                    target_language=self.project.target_language,
                    source_language=self.project.source_language,
                )
            except (OSError, ValueError):
                out["registered"] = None
            self._adopt_installed_schema()
        return out

    # ==================================================================
    # catalog: publish a translation and import existing localization
    # ==================================================================
    def _default_catalog_dir(self) -> str:
        saved = str(self._settings.value("catalog_publish_dir", "") or "")
        if saved:
            return saved
        bases: list[str] = []
        if self.schema_path:
            bases.append(os.path.dirname(os.path.abspath(self.schema_path)))
        if self.project_path:
            bases.append(os.path.dirname(os.path.abspath(self.project_path)))
        bases.append(os.getcwd())
        for base in bases:
            for candidate in (
                os.path.join(base, "achlocalizer-catalog", "catalog", "v1"),
                os.path.join(os.path.dirname(base), "achlocalizer-catalog", "catalog", "v1"),
            ):
                if os.path.isdir(candidate):
                    return candidate
        return ""

    def publish_to_catalog(
        self,
        out_dir: str,
        *,
        version: str = "1.0.0",
        license: str = "CC-BY-4.0",
        authors: Optional[list[str]] = None,
        game: str = "",
        description: str = "",
        updated_at: Optional[str] = None,
        rebuild_index: bool = True,
        profile_id: str = "default",
        team: str = "Default",
    ) -> dict[str, Any]:
        """Write a catalog ``translation.json`` for the current project.

        The file is stored at ``<out_dir>/games/<appid>/<language>.json``;
        the original schema and Steam files are never touched.
        """
        if self.project is None:
            raise RuntimeError("Проект не открыт")
        out_dir = os.path.abspath(out_dir) if str(out_dir or "").strip() else ""
        if not out_dir:
            raise ValueError("Не указана папка catalog/v2 репозитория каталога")
        translation = translation_from_project(
            self.project,
            profile_id=profile_id,
            team=team,
            version=version or "1.0.0",
            license=license or "",
            authors=authors or [],
            updated_at=updated_at,
            game=game or None,
            description=description or "",
        )
        team_dir = os.path.join(out_dir, "teams", translation["profile_id"])
        os.makedirs(team_dir, exist_ok=True)
        profile_path = os.path.join(team_dir, "profile.json")
        if not os.path.exists(profile_path):
            from ..catalog import PROFILE_FORMAT, PROFILE_FORMAT_VERSION
            import json as _json
            profile_data = {
                "format": PROFILE_FORMAT, "format_version": PROFILE_FORMAT_VERSION,
                "id": translation["profile_id"], "team": translation["team"],
                "language": translation["language"],
                "created_at": translation.get("updated_at") or "",
                "description": translation.get("description", ""),
                "license": translation.get("license", ""),
                "rules_url": "", "glossary_url": "",
            }
            with open(profile_path, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(_json.dumps(profile_data, ensure_ascii=False, indent=2) + "\n")
        rel_path = os.path.join("teams", translation["profile_id"], "games", f"{translation['app_id']}.json")
        path = os.path.join(out_dir, rel_path)
        write_translation_file(path, translation)
        fields = sum(len(v) for v in translation["entries"].values())
        with open(path, "rb") as fh:
            digest = sha256_bytes(fh.read())
        result: dict[str, Any] = {
            "ok": True,
            "path": path,
            "rel_path": rel_path,
            "app_id": translation["app_id"],
            "game": translation["game"],
            "language": translation["language"],
            "profile_id": translation["profile_id"],
            "team": translation["team"],
            "version": translation["version"],
            "achievements": len(translation["entries"]),
            "fields": fields,
            "sha256": digest,
            "translation": translation,
            "index": None,
            "index_path": None,
        }
        if rebuild_index:
            index = write_catalog_index(out_dir)
            result["index"] = index
            result["index_path"] = os.path.join(out_dir, "index.json")
        return result

    def publish_dialog(self) -> None:
        if self.project is None:
            return
        dialog = PublishDialog(
            self,
            app_id=self.project.app_id,
            game=self.project.gamename,
            language=self.project.target_language,
            default_dir=self._default_catalog_dir(),
            default_author=str(self._settings.value("catalog_author", "") or ""),
            tokens=self._t,
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        values = dialog.values()
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            result = self.publish_to_catalog(
                values["out_dir"],
                version=values["version"],
                license=values["license"],
                authors=values["authors"],
                game=values["game"],
                description=values["description"],
                rebuild_index=values["rebuild_index"],
            )
        except Exception as exc:  # noqa: BLE001
            self._error_box(
                "Публикация не выполнена",
                "Не удалось подготовить файл перевода для каталога.",
                _decode_error_text(exc),
            )
            return
        finally:
            if QApplication.overrideCursor() is not None:
                QApplication.restoreOverrideCursor()
        out_dir = os.path.abspath(values["out_dir"])
        try:
            self._settings.setValue("catalog_publish_dir", out_dir)
            if values["authors"]:
                self._settings.setValue("catalog_author", ", ".join(values["authors"]))
        except Exception:  # noqa: BLE001 - settings are best-effort
            pass
        lines = [
            "Файл перевода для каталога сохранён:",
            result["path"],
            f"{result['game']} (App ID {result['app_id']}), язык {result['language']}, версия {result['version']}",
            f"Достижений: {result['achievements']}; полей: {result['fields']}; SHA-256: {result['sha256']}",
        ]
        if result.get("index") is not None:
            lines.append(
                f"Индекс пересобран: {result['index_path']} (записей: {len(result['index']['entries'])})"
            )
        lines.extend(
            [
                "",
                "Дальше:",
                "1. Проверьте каталог: python tools/validate_catalog.py catalog/v1",
                f"2. Закоммитьте {result['rel_path'].replace(os.sep, '/')} и index.json в ветку community "
                "репозитория achlocalizer-catalog и откройте pull request.",
                "3. После одобрения изменения попадут в release; CI подпишет индекс и опубликует каталог на GitHub Pages.",
            ]
        )
        self._set_status(f"Перевод для каталога подготовлен: {result['path']}")
        self._info_box("Публикация подготовлена", "\n".join(lines))

    def _apply_imported_entries(
        self,
        entries: dict[str, dict[str, str]],
        *,
        source_label: str,
        format_name: str,
        extra_unknown: Optional[list[str]] = None,
    ) -> dict[str, Any]:
        if self.project is None:
            raise RuntimeError("Проект не открыт")
        applied = unchanged = skipped_empty = 0
        unknown = list(extra_unknown or [])
        unknown_fields: list[str] = []
        for key, fields in entries.items():
            item = self.project.item_by_key(key)
            if item is None:
                item, _reason = self.project.resolve(api_name=key)
            if item is None:
                unknown.append(key)
                continue
            for field_name, raw_value in fields.items():
                value = str(raw_value or "")
                if not value.strip():
                    skipped_empty += 1
                    continue
                state = item.get_field(field_name)
                if state is None or not state.translatable:
                    unknown_fields.append(f"{key}/{field_name}")
                    continue
                if state.translation == value:
                    unchanged += 1
                else:
                    state.translation = value
                    applied += 1
        return {
            "ok": True,
            "format": format_name,
            "source": source_label,
            "applied": applied,
            "unchanged": unchanged,
            "skipped_empty": skipped_empty,
            "unknown": unknown,
            "unknown_fields": unknown_fields,
        }

    def _after_localization_import(self, report: dict[str, Any]) -> None:
        if not report.get("applied"):
            return
        self.dirty = True
        selected = self.table.currentRow()
        self.fill_table()
        if 0 <= selected < self.table.rowCount():
            self.table.selectRow(selected)
        self._update_title()
        self._update_ui_state()

    def import_localization_from_schema(self, path: str) -> dict[str, Any]:
        """Import target-language texts from an existing Steam schema (.bin)."""
        if self.project is None:
            raise RuntimeError("Проект не открыт")
        path = os.path.abspath(path)
        with open(path, "rb") as fh:
            raw = fh.read()
        schema = SteamSchema(parse_kv_binary(raw), path=path)
        if schema.app_id and self.project.app_id and str(schema.app_id) != str(self.project.app_id):
            raise ValueError(
                f"Другая игра: в схеме App ID {schema.app_id}, в проекте App ID {self.project.app_id}"
            )
        schema_items = {it.key: it for it in schema.items}
        by_api = {it.api_name: it for it in schema.achievements if it.api_name}
        target = self.project.target_language
        entries: dict[str, dict[str, str]] = {}
        extra_unknown: list[str] = []
        for item in self.project.items:
            s_item = schema_items.get(item.key)
            if s_item is None and item.api_name:
                s_item = by_api.get(item.api_name)
            if s_item is None:
                extra_unknown.append(item.key)
                continue
            for field_name, state in item.fields():
                if not state.translatable:
                    continue
                slot = getattr(s_item, "title" if field_name == "title" else "desc", None)
                if slot is None:
                    continue
                entries.setdefault(item.key, {})[field_name] = slot.existing_text(target) or ""
        report = self._apply_imported_entries(
            entries,
            source_label=path,
            format_name="schema",
            extra_unknown=extra_unknown,
        )
        report.update({"app_id": schema.app_id, "language": target})
        self._after_localization_import(report)
        return report

    def import_localization_from_catalog(self, path: str) -> dict[str, Any]:
        """Import a catalog ``translation.json`` into the current project."""
        if self.project is None:
            raise RuntimeError("Проект не открыт")
        path = os.path.abspath(path)
        try:
            with open(path, "r", encoding="utf-8") as fh:
                raw = json.load(fh)
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError(f"Не удалось прочитать файл перевода каталога: {exc}") from exc
        if isinstance(raw, dict) and raw.get("format") == FORMAT_NAME:
            raise ValueError(
                "Это файл проекта AchLocalizer (project.json). Откройте его командой «Открыть проект…»."
            )
        translation = load_catalog_translation(path)
        if self.project.app_id and str(translation["app_id"]) != str(self.project.app_id):
            raise ValueError(
                f"Другая игра: файл каталога для App ID {translation['app_id']}, "
                f"в проекте App ID {self.project.app_id}"
            )
        incoming_lang = normalize_language(translation["language"]) or str(translation["language"])
        if incoming_lang != self.project.target_language:
            raise ValueError(
                f"Язык перевода в файле ({incoming_lang}) не совпадает с целевым языком проекта "
                f"({self.project.target_language}). Переключите язык перевода в редакторе и повторите импорт."
            )
        report = self._apply_imported_entries(
            translation["entries"],
            source_label=path,
            format_name="catalog",
        )
        report.update(
            {
                "app_id": translation["app_id"],
                "language": incoming_lang,
                "version": translation.get("version", ""),
            }
        )
        self._after_localization_import(report)
        return report

    def import_localization_file(self, path: str) -> dict[str, Any]:
        """Auto-detect a schema ``.bin`` or catalog ``translation.json`` and import it."""
        path = os.path.abspath(path)
        ext = os.path.splitext(path)[1].lower()
        if ext == ".json":
            return self.import_localization_from_catalog(path)
        if ext == ".bin":
            return self.import_localization_from_schema(path)
        with open(path, "rb") as fh:
            head = fh.read(64).lstrip()
        if head.startswith(b"{"):
            return self.import_localization_from_catalog(path)
        return self.import_localization_from_schema(path)

    def import_localization_dialog(self) -> None:
        if self.project is None:
            return
        start = os.path.dirname(self.schema_path) if self.schema_path else ""
        path, _filter = QFileDialog.getOpenFileName(
            self,
            "Импорт текущей локализации",
            start,
            "Текущая локализация (*.bin *.json);;Схема Steam (*.bin);;"
            "Перевод каталога (*.json);;Все файлы (*.*)",
        )
        if not path:
            return
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            report = self.import_localization_file(path)
        except Exception as exc:  # noqa: BLE001
            self._error_box(
                "Не удалось импортировать локализацию",
                "Файл не удалось использовать как схему Steam или перевод каталога.",
                _decode_error_text(exc),
            )
            return
        finally:
            if QApplication.overrideCursor() is not None:
                QApplication.restoreOverrideCursor()
        kind = "схема Steam" if report["format"] == "schema" else "перевод каталога"
        lines = [
            "Импорт текущей локализации завершён.",
            f"Источник: {path}",
            f"Тип: {kind}; App ID {report.get('app_id') or '—'}; язык {report.get('language', self.project.target_language)}",
            f"Применено полей: {report['applied']}, без изменений: {report['unchanged']}, пустых: {report['skipped_empty']}",
            f"Неизвестных ID: {len(report['unknown'])}, неизвестных полей: {len(report['unknown_fields'])}",
        ]
        if not report["applied"]:
            lines.append(
                "Новых переводов не найдено: в источнике нет непустых строк на языке проекта, "
                "отличающихся от текущих."
            )
        if report["unknown"][:8]:
            lines.append("Неизвестные ID: " + ", ".join(report["unknown"][:8]))
        if report["unknown_fields"][:8]:
            lines.append("Неизвестные поля: " + ", ".join(report["unknown_fields"][:8]))
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Information if report["applied"] else QMessageBox.Icon.Warning)
        box.setWindowTitle("Импорт текущей локализации")
        box.setText("\n".join(lines[:6]))
        if len(lines) > 6:
            box.setDetailedText("\n".join(lines[6:]))
        box.exec()
        self._set_status(
            f"Импорт локализации: применено полей {report['applied']}, без изменений {report['unchanged']}"
        )

    def build_to_file_dialog(self) -> None:
        if self.project is None:
            return
        data, report = self.build_current()
        if data is None:
            self._error_box(
                "Сборка не выполнена",
                "Собранная схема не прошла проверку. Файлы не изменены.",
                "\n".join(report.get("errors", [])[:20]),
            )
            return
        if report.get("changed", 0) == 0:
            self._info_box(
                "Изменений нет",
                "Ни один перевод не отличается от текста, уже присутствующего в схеме.\n"
                "Собранный файл был бы побайтово равен оригиналу.",
            )
            return
        default = f"UserGameStatsSchema_{self.project.app_id}.bin"
        path, _filter = QFileDialog.getSaveFileName(self, "Собрать схему в файл", default, "Схема достижений (*.bin)")
        if not path:
            return
        if not path.lower().endswith(".bin"):
            path += ".bin"
        result = self.build_to_path(path)
        if not result["ok"]:
            self._error_box(
                "Сборка не выполнена",
                "Не удалось записать или проверить собранный файл.",
                "\n".join(result.get("errors", []) + report.get("errors", [])[:10]),
            )
            return
        v = result["verification"]
        lines = [
            f"Файл собран и проверен перечитыванием:\n{result['output']}",
            f"Размер: {v['size']} байт; SHA-256: {v['sha256']}",
            f"Изменено полей: {report.get('changed')} (добавлено {report.get('added')}, обновлено {report.get('updated')}); "
            f"достижений в файле: {v.get('achievements')}",
            "",
            "Оригинальная схема не изменялась. Чтобы применить перевод в Steam, используйте «Установить в Steam…».",
        ]
        warnings = report.get("warnings", [])
        if warnings:
            lines.append("")
            lines.extend("Предупреждение: " + w for w in warnings[:6])
        self._set_status(f"Собрано в файл: {result['output']} (изменено полей: {report.get('changed')})")
        self._info_box("Сборка выполнена", "\n".join(lines))

    def install_dialog(self) -> None:
        if self.project is None:
            return
        if not self.schema_path:
            self._error_box("Нет схемы", "Не удалось определить путь к исходной схеме.")
            return
        data, report = self.build_current()
        if data is None:
            self._error_box(
                "Установка не выполнена",
                "Собранная схема не прошла проверку. Оригинальный файл не изменён.",
                "\n".join(report.get("errors", [])[:20]),
            )
            return
        changed = int(report.get("changed", 0) or 0)
        already_installed = changed == 0
        in_steam_cache = "appcache" in self.schema_path.replace("/", "\\").lower().split("\\")
        steam_running = is_steam_running()
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Question)
        box.setWindowTitle("Защитить перевод в Steam?" if already_installed else "Установить перевод в Steam?")
        if already_installed:
            # The schema already contains this translation (for example it was
            # installed earlier).  Do not stop here: the auto mode still enables
            # offline mode, relaunches Steam and guards the file against a
            # repeated Steam overwrite (and re-applies the translation if needed).
            intro = (
                "В файле схемы уже находится этот перевод — изменяемых полей: 0.\n"
                f"{self.schema_path}\n\n"
                + ("" if in_steam_cache else "Внимание: файл не находится в папке appcache\\stats Steam — будет изменён указанный файл.\n\n")
                + "При онлайн-запуске Steam может перезаписать схему оригиналом. Автоматический режим "
                "перезапустит Steam и будет следить за файлом, повторно применяя перевод, если Steam его всё же "
                "затёр. При необходимости включите автономный режим Steam флажком ниже — тогда перевод не будет "
                "зависеть от перезаписи."
            )
            auto_label = "Перезапустить Steam" if steam_running else "Запустить Steam"
            box.setText(intro + "\n\nВыберите действие:")
            auto_btn = box.addButton(auto_label, QMessageBox.ButtonRole.AcceptRole)
            only_btn = None
            box.setDefaultButton(auto_btn)
        else:
            intro = (
                "Будет изменён файл схемы:\n"
                f"{self.schema_path}\n\n"
                f"Изменяемых полей: {changed}.\n"
                "Перед записью оригинал сохраняется в резервную копию, после записи файл перечитывается и проверяется; "
                "при ошибке оригинал восстанавливается автоматически.\n\n"
                + ("" if in_steam_cache else "Внимание: файл не находится в папке appcache\\stats Steam — будет изменён указанный файл.\n\n")
            )
            if steam_running:
                auto_text = (
                    "Steam сейчас запущен. Автоматический режим: инструмент закроет Steam, установит перевод, "
                    "запустит Steam и 30 секунд проследит, чтобы схема не была затёрта (при перезаписи перевод "
                    "применяется повторно). Автономный режим Steam можно включить флажком ниже."
                )
                auto_label = "Установить и перезапустить Steam"
            else:
                auto_text = (
                    "Автоматический режим: инструмент установит перевод, запустит Steam и 30 секунд проследит, "
                    "чтобы схема не была затёрта (при перезаписи перевод применяется повторно). Автономный режим "
                    "Steam можно включить флажком ниже."
                )
                auto_label = "Установить и запустить Steam"
            box.setText(intro + auto_text + "\n\nВыберите действие:")
            auto_btn = box.addButton(auto_label, QMessageBox.ButtonRole.AcceptRole)
            only_btn = box.addButton("Только установить", QMessageBox.ButtonRole.ActionRole)
            box.setDefaultButton(auto_btn)
        box.addButton("Отмена", QMessageBox.ButtonRole.RejectRole)
        offline_check = QCheckBox("Запустить Steam в автономном режиме (WantsOfflineMode=1 в loginusers.vdf)")
        offline_check.setChecked(False)
        offline_check.setToolTip(
            "Автономный режим не даёт Steam перезаписывать схему, но отключает онлайн-функции Steam, пока вы не "
            "выберете «Перейти в онлайн». По умолчанию Steam остаётся онлайн, а перевод защищает сторож."
        )
        box.setCheckBox(offline_check)
        box.exec()
        clicked = box.clickedButton()
        if clicked is auto_btn:
            self._auto_install_dialog(report, offline=bool(offline_check.isChecked()))
            return
        if only_btn is None or clicked is not only_btn:
            return

        # --- manual install only (backup + write + verify, no Steam control) ---
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            result = self.install_current()
        finally:
            QApplication.restoreOverrideCursor()
        installed = result.get("install") or {}
        if not result.get("ok"):
            errors = installed.get("errors", []) or ["неизвестная ошибка"]
            lines = [
                "Перевод НЕ установлен.",
                f"Файл: {self.schema_path}",
                "Оригинал не изменён или автоматически восстановлен из резервной копии."
                if installed.get("restored_from_backup")
                else "Оригинал не изменён.",
            ]
            self._set_status("Установка не выполнена: " + "; ".join(errors[:3]))
            self._error_box("Установка не выполнена", "\n".join(lines), "\n".join("Ошибка: " + e for e in errors))
            return
        backup = installed.get("backup") or {}
        self._set_status(f"Перевод установлен в {self.schema_path}; резервная копия: {backup.get('backup_id', '—')}")
        success_lines = [
            "Файл схемы обновлён и проверен перечитыванием:",
            str(self.schema_path),
            "",
            f"Изменено полей: {report.get('changed')}.",
            f"Резервная копия: {backup.get('backup_id', '—')}",
            str(backup.get("backup_path", "")),
            "",
        ]
        if installed.get("steam_running"):
            success_lines.extend(
                [
                    "Steam сейчас запущен — чтобы перевод появился в Steam:",
                    "1) полностью закройте Steam;",
                    "2) запустите Steam в автономном режиме (или используйте «Установить и перезапустить Steam»);",
                    "3) запустите игру.",
                    "В онлайн-режиме Steam при запуске обновляет схемы достижений и может снова перезаписать файл "
                    "(подробнее: docs/steam-cache.md).",
                ]
            )
        else:
            success_lines.extend(
                [
                    "Чтобы Steam не перезаписал схему: запускайте Steam в автономном режиме (или не допускайте "
                    "обновления кэша) и не устанавливайте перевод при запущенном Steam (docs/steam-cache.md).",
                ]
            )
        self._info_box(
            "Перевод установлен",
            "\n".join(success_lines),
            "\n".join(installed.get("warnings", [])),
        )

    def _auto_install_dialog(self, report: dict, *, offline: bool = False) -> None:
        """Run the automatic install in the GUI with a modal progress dialog."""
        dialog = QProgressDialog("Подготовка…", "", 0, 0, self)
        dialog.setWindowTitle("Автоматическая установка в Steam")
        dialog.setWindowModality(Qt.WindowModality.WindowModal)
        dialog.setCancelButton(None)
        dialog.setMinimumDuration(0)
        dialog.setAutoClose(False)
        dialog.setAutoReset(False)
        dialog.setMinimumWidth(480)

        def on_progress(message: str) -> None:
            dialog.setLabelText(message)
            QApplication.processEvents()

        dialog.show()
        QApplication.processEvents()
        try:
            result = self.auto_install_current(
                relaunch=True, offline=offline, guard_seconds=30.0, progress=on_progress
            )
        except Exception as exc:  # noqa: BLE001
            dialog.close()
            dialog.deleteLater()
            self._error_box(
                "Автоустановка не выполнена",
                "Непредвиденная ошибка автоматической установки.",
                _decode_error_text(exc),
            )
            return
        finally:
            dialog.close()
            dialog.deleteLater()
        auto = result.get("auto") or {}
        if not result.get("ok"):
            errors = list(auto.get("errors") or []) or ["неизвестная ошибка"]
            lines = ["Автоматическая установка НЕ завершена.", f"Файл: {self.schema_path}"]
            if auto.get("final_state") == "overwritten":
                lines.append(
                    "Файл схемы затёрт (вероятно, Steam перезаписывает его в онлайн-режиме). Резервные копии "
                    "сохранены: повторите установку с включённым флажком «Запустить Steam в автономном режиме» "
                    "(или переведите Steam в автономный режим вручную)."
                )
            else:
                lines.append(
                    "Если установка не начиналась — оригинал не изменён; если перевод уже был установлен, "
                    "он остался в файле, а резервная копия сохранена."
                )
            detail_parts = ["Ошибка: " + e for e in errors]
            if auto.get("steps"):
                detail_parts.append("")
                detail_parts.append("Шаги:")
                detail_parts.extend("• " + s for s in auto.get("steps", []))
            self._set_status("Автоустановка не завершена: " + "; ".join(errors[:3]))
            self._error_box("Автоустановка не завершена", "\n".join(lines), "\n".join(detail_parts))
            return
        install_report = auto.get("install") or {}
        backup = install_report.get("backup") or {}
        self._set_status(
            f"Перевод в {self.schema_path}; "
            + (f"резервная копия: {backup.get('backup_id')}" if backup else "запись не потребовалась")
        )
        lines = [
            "Файл схемы проверен перечитыванием:" if install_report.get("skipped") == "already_installed" else "Файл схемы обновлён и проверен перечитыванием:",
            str(self.schema_path),
            "",
        ]
        if auto.get("already_installed"):
            lines.append("Перевод уже находился в схеме — запись при старте не потребовалась.")
        else:
            lines.append(f"Изменено полей: {report.get('changed')}.")
        if backup:
            lines.append(f"Резервная копия: {backup.get('backup_id', '—')}")
            lines.append(str(backup.get("backup_path", "")))
        lines.append("")
        was_offline = bool(auto.get("offline"))
        if auto.get("was_running"):
            lines.append(
                "Steam был закрыт и перезапущен в автономном режиме."
                if was_offline
                else "Steam был закрыт и перезапущен; перевод защищает сторож."
            )
        elif auto.get("relaunch"):
            lines.append(
                "Steam запущен в автономном режиме."
                if was_offline
                else "Steam запущен; перевод защищает сторож."
            )
        else:
            lines.append("Steam не запускался (установка без перезапуска).")
        if auto.get("steam_started") is False:
            lines.append("Процесс Steam не появился за отведённое время — проверьте, запущен ли Steam.")
        if auto.get("reapplied"):
            lines.append(
                f"Steam пытался перезаписать схему — перевод применён повторно ({auto.get('reapplied')} раз(а))."
            )
        if auto.get("final_state") == "installed":
            lines.append("Наблюдение завершено: перевод на месте, Steam схему не затёр.")
        detail = "\n".join(
            list(auto.get("steps", [])) + [("Предупреждение: " + w) for w in auto.get("warnings", [])]
        )
        self._info_box("Перевод установлен", "\n".join(lines), detail)

    def restore_dialog(self) -> None:
        app_id = self.project.app_id if self.project is not None else None
        try:
            records = list_backups(self.backup_root, app_id)
        except Exception as exc:  # noqa: BLE001
            self._error_box("Не удалось прочитать резервные копии", str(exc))
            return
        if not records:
            self._info_box(
                "Резервных копий нет",
                "В папке резервных копий пока нет записей"
                + (f" для App ID {app_id}." if app_id else "."),
            )
            return
        labels = []
        state_ru = {
            "installed": "файл сейчас: перевод установлен",
            "original": "файл сейчас: оригинал",
            "changed": "файл сейчас: изменён",
            "missing": "файл отсутствует",
        }
        annotated = annotate_current_file_states(records)
        for rec, info in zip(records, annotated):
            exists = "" if os.path.isfile(rec.backup_path) else "  [ФАЙЛ ОТСУТСТВУЕТ]"
            current_state = info.get("current_file_state", "unknown")
            state_note = f"  ·  {state_ru[current_state]}" if current_state in state_ru else ""
            labels.append(f"{rec.backup_id}  ·  {rec.created}  ·  App ID {rec.app_id}  ·  {rec.status}{state_note}{exists}")
        label, ok = QInputDialog.getItem(
            self, "Восстановить оригинал", "Выберите резервную копию (новые сверху):", labels, 0, False
        )
        if not ok or label not in labels:
            return
        record = records[labels.index(label)]
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("Восстановить оригинал?")
        box.setText(
            f"Файл:\n{record.original_path}\n\nбудет заменён оригиналом из резервной копии {record.backup_id}.\n"
            "Несохранённые правки в текущем проекте будут сброшены. Продолжить?"
        )
        box.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        box.setDefaultButton(QMessageBox.StandardButton.No)
        if box.exec() != QMessageBox.StandardButton.Yes:
            return
        report = restore_backup(record, backup_root=self.backup_root)
        if not report.get("ok"):
            self._error_box("Восстановление не выполнено", "\n".join(report.get("errors", [])), "")
            self._set_status("Восстановление не выполнено: " + "; ".join(report.get("errors", [])[:2]))
            return
        self._set_status(f"Оригинал восстановлен из копии {record.backup_id}: {report.get('target_path')}")
        self._info_box(
            "Оригинал восстановлен",
            f"Файл восстановлен и проверен:\n{report.get('target_path')}\n\nSHA-256: {report.get('sha256')}",
        )
        # Reload the restored schema if it is the one currently open.
        current = os.path.normcase(os.path.abspath(self.schema_path)) if self.schema_path else ""
        target = os.path.normcase(os.path.abspath(report.get("target_path", "")))
        self.dirty = False
        if current and current == target:
            self.load_schema(self.schema_path or "")

    def about_dialog(self) -> None:
        self._info_box(
            f"{APP_NAME} {__version__}",
            "Локализация достижений Steam без потерь.\n\n"
            "• Читает и собирает бинарные схемы UserGameStatsSchema_<App ID>.bin (Valve KeyValues binary).\n"
            "• Русский язык — полноценный язык перевода наравне с остальными (без списков исключений).\n"
            "• Неизменённые данные сохраняются побайтово, пустой перевод никогда не стирает текст из схемы.\n"
            "• Перед установкой создаётся резервная копия; после записи файл перечитывается и проверяется.\n\n"
            "Командная строка: achloc --help\n"
            "Чтобы перевод появился в Steam: устанавливайте его при закрытом Steam и запускайте Steam в автономном "
            "режиме — в онлайн-режиме Steam обновляет кэш appcache\\stats и может вернуть оригинал "
            "(подробнее: docs/steam-cache.md).\n"
            "Ограничения: legacy-поля (обычная строка вместо языковой карты) доступны только для чтения.\n"
            "Оформление: дизайн-система проекта (Montserrat, светлая и тёмная темы).",
        )

    # ==================================================================
    # window
    # ==================================================================
    def closeEvent(self, event: Any) -> None:  # noqa: N802 - Qt API name
        if not self._confirm_discard():
            event.ignore()
            return
        event.accept()


def main(argv: Optional[list[str]] = None) -> int:
    """Start the GUI.

    Optional arguments: a path to a schema ``.bin`` to open on start;
    ``--smoke-test [schema.bin]`` creates the window, loads the schema (if
    given), processes events and exits with 0/1 without entering the event
    loop — used to verify frozen (PyInstaller) builds and CI environments.
    """
    args = list(argv) if argv is not None else sys.argv[1:]
    smoke = "--smoke-test" in args
    files = [a for a in args if a != "--smoke-test"]
    app = QApplication.instance() or QApplication([sys.argv[0]])
    app.setApplicationName(APP_NAME)
    app.setOrganizationName("AchLocalizer")
    app.setApplicationVersion(__version__)
    app.setWindowIcon(app_icon())
    ensure_fonts()
    app_font = QFont("Montserrat")
    app_font.setPixelSize(14)
    app.setFont(app_font)
    try:
        app.setStyle("Fusion")
    except Exception:  # noqa: BLE001
        pass
    window = MainWindow(startup_discover=not smoke)
    window.show()
    if smoke:
        ok = True
        for arg in files:
            if arg.lower().endswith(".bin") and os.path.isfile(arg):
                ok = window.load_schema(arg, quiet=True)
                break
        for _ in range(3):
            app.processEvents()
        window.dirty = False
        window.close()
        app.processEvents()
        return 0 if ok else 1
    # Optional command-line argument: path to a schema .bin to open on start.
    for arg in files:
        if arg.lower().endswith(".bin") and os.path.isfile(arg):
            QTimer.singleShot(0, lambda p=arg: window.load_schema(p))
            break
    return app.exec()


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
