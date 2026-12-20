"""GUI smoke tests using the offscreen Qt platform (no visible window needed)."""

from __future__ import annotations

import hashlib
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtGui import QColor, QPixmap  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from helpers import build_demo_schema, build_schema  # noqa: E402
from achlocalizer.core.kv import parse_kv_binary  # noqa: E402
from achlocalizer.core.schema import SteamSchema  # noqa: E402
from achlocalizer.localization.project import LocalizationProject  # noqa: E402
from achlocalizer.ui.app import (  # noqa: E402
    COL_KEY,
    COL_ORIG_TITLE,
    COL_STATUS,
    COL_TR_DESC,
    COL_TR_TITLE,
    COLOR_MISSING,
    DARK,
    LIGHT,
    MainWindow,
)


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app
    app.processEvents()


def _visible_rows(win: MainWindow) -> list[int]:
    return [r for r in range(win.table.rowCount()) if not win.table.isRowHidden(r)]


def test_gui_full_flow(qapp, tmp_path, demo_bytes):
    schema_path = tmp_path / "UserGameStatsSchema_999001.bin"
    schema_path.write_bytes(demo_bytes)

    win = MainWindow(startup_discover=False, theme="light", steam_api_key="", sgdb_api_key="", direct_cdn_icons=False)
    win.show()
    qapp.processEvents()
    try:
        assert win.load_schema(str(schema_path), quiet=True) is True
        assert win.table.rowCount() == 9
        assert win.table.columnCount() == 6
        assert "999001" in win.schema_label.text() and "Clockwork Citadel" in win.schema_label.text()
        assert "999001" in win.windowTitle() and not win.windowTitle().startswith("●")
        assert win.stats_label.text() == "Переведено полей: 5 / 16  ·  изменено элементов: 0"
        assert win.project is not None and win.project.target_language == "russian"

        # table content and visual markers
        assert win.table.item(0, COL_KEY).text() == "ACH_FIRST_STEP"
        assert win.table.item(0, COL_KEY).toolTip().count("stats/0/bits/0") == 1
        assert win.table.item(0, COL_ORIG_TITLE).text() == "First Step"
        title_cell = win.table.item(0, COL_TR_TITLE)
        assert title_cell.text() == ""
        assert title_cell.background().color() == COLOR_MISSING
        assert title_cell.flags() & Qt.ItemFlag.ItemIsEditable
        assert not (win.table.item(0, COL_KEY).flags() & Qt.ItemFlag.ItemIsEditable)
        assert not (win.table.item(0, COL_ORIG_TITLE).flags() & Qt.ItemFlag.ItemIsEditable)
        # existing translation row
        alch_row = [it.key for it in win.project.items].index("ACH_ALCHEMIST")
        assert win.table.item(alch_row, COL_TR_TITLE).text() == "«Утро» алхимика — Ёж и Ко"
        assert "переведено" in win.table.item(alch_row, COL_STATUS).text()
        assert "изменено" not in win.table.item(alch_row, COL_STATUS).text()

        # selection -> card
        win.table.selectRow(0)
        qapp.processEvents()
        assert win.card_heading.text() == "First Step"
        assert "ACH_FIRST_STEP" in win.card_sub.text()
        assert win.card_orig_title.text() == "First Step"
        assert win.card_orig_desc.text() == "Complete the tutorial chapter."
        assert win.card_tr_title.text().startswith("—")
        assert win.card_status.text().startswith("Статус: не переведено")

        # inline editing
        win.table.item(0, COL_TR_TITLE).setText("Первый шаг — «ёлка»")
        win.table.item(0, COL_TR_DESC).setText("Пройдите обучающую главу.\nВторая строка.")
        qapp.processEvents()
        item = win.project.item_by_key("ACH_FIRST_STEP")
        assert item.title.translation == "Первый шаг — «ёлка»"
        assert item.desc.translation == "Пройдите обучающую главу.\nВторая строка."
        assert win.dirty is True
        assert win.windowTitle().startswith("●")
        status_text = win.table.item(0, COL_STATUS).text()
        assert "переведено" in status_text and "изменено" in status_text
        assert "7 / 16" in win.stats_label.text() and "изменено элементов: 1" in win.stats_label.text()
        assert win.card_heading.text() == "Первый шаг — «ёлка»"
        assert win.card_tr_title.text() == "Первый шаг — «ёлка»"
        assert win.card_status.text().startswith("Статус: переведено")
        assert "translated" not in win.card_status.text()

        # search and filters
        win.search_edit.setText("Первый шаг")
        qapp.processEvents()
        assert _visible_rows(win) == [0]
        win.search_edit.setText("ACH_ALCHEMIST")
        qapp.processEvents()
        assert _visible_rows(win) == [alch_row]
        win.search_edit.setText("несуществующий текст")
        qapp.processEvents()
        assert _visible_rows(win) == []
        win.search_edit.setText("")
        qapp.processEvents()
        assert len(_visible_rows(win)) == 9

        win.chk_untranslated.setChecked(True)
        qapp.processEvents()
        untranslated_rows = _visible_rows(win)
        assert 0 not in untranslated_rows  # now complete
        assert alch_row not in untranslated_rows  # already translated in schema
        empty_desc_row = [it.key for it in win.project.items].index("ACH_EMPTY_DESC")
        assert empty_desc_row in untranslated_rows
        win.chk_untranslated.setChecked(False)

        win.chk_changed.setChecked(True)
        qapp.processEvents()
        assert _visible_rows(win) == [0]
        win.chk_changed.setChecked(False)
        win.chk_untranslated.setChecked(True)
        win.chk_changed.setChecked(True)
        qapp.processEvents()
        assert _visible_rows(win) == []  # changed row is fully translated -> filtered out by "untranslated"
        win.chk_untranslated.setChecked(False)
        win.chk_changed.setChecked(False)
        qapp.processEvents()

        # save project JSON
        project_path = tmp_path / "gui_project.json"
        assert win.save_project_to(str(project_path)) is True
        assert win.dirty is False and not win.windowTitle().startswith("●")
        saved = LocalizationProject.load(str(project_path))
        assert saved.item_by_key("ACH_FIRST_STEP").title.translation == "Первый шаг — «ёлка»"
        assert win.project_path == str(project_path)

        # export CSV, edit it like a translator, import back
        csv_path = tmp_path / "gui_export.csv"
        assert win.export_to(str(csv_path), "flat") == "csv"
        wide_path = tmp_path / "gui_export_wide.csv"
        assert win.export_to(str(wide_path), "wide") == "csv"
        json_path = tmp_path / "gui_export.json"
        assert win.export_to(str(json_path)) == "json"
        assert os.path.getsize(csv_path) > 0 and os.path.getsize(wide_path) > 0 and os.path.getsize(json_path) > 0

        import csv as _csv

        with open(csv_path, encoding="utf-8-sig", newline="") as fh:
            rows = list(_csv.DictReader(fh))
        for row in rows:
            if row["key"] == "ACH_FIRST_STEP" and row["field"] == "title":
                row["translation"] = "Импортированный заголовок — Ё"
            if row["key"] == "ACH_FIRST_STEP" and row["field"] == "description":
                row["translation"] = ""  # empty must not overwrite the GUI edit
            if row["key"] == "ACH_EMPTY_DESC" and row["field"] == "title":
                row["translation"] = "Молчаливый наблюдатель"
        rows.reverse()
        with open(csv_path, "w", encoding="utf-8-sig", newline="") as fh:
            writer = _csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
            writer.writeheader()
            writer.writerows(rows)
        report = win.import_from(str(csv_path))
        assert report.ok and report.applied == 2
        assert win.dirty is True
        assert win.project.item_by_key("ACH_FIRST_STEP").title.translation == "Импортированный заголовок — Ё"
        assert win.project.item_by_key("ACH_FIRST_STEP").desc.translation == "Пройдите обучающую главу.\nВторая строка."
        assert win.table.item(0, COL_TR_TITLE).text() == "Импортированный заголовок — Ё"
        assert win.project.item_by_key("ACH_EMPTY_DESC").title.translation == "Молчаливый наблюдатель"

        # dry-run import does not change the table
        dry = win.import_from(str(csv_path), dry_run=True)
        assert dry.ok and dry.applied == 0 and win.project.item_by_key("ACH_FIRST_STEP").title.translation == "Импортированный заголовок — Ё"

        # build to a separate file and verify it
        built_path = tmp_path / "gui_built.bin"
        result = win.build_to_path(str(built_path))
        assert result["ok"] is True, result
        assert result["report"]["changed"] == 3  # first title + first description (kept) + empty_desc title
        assert result["verification"]["bytes_equal"] is True and result["verification"]["parses"] is True
        rebuilt = SteamSchema(parse_kv_binary(built_path.read_bytes()))
        assert rebuilt.find_item("ACH_FIRST_STEP").title.existing_text("russian") == "Импортированный заголовок — Ё"
        assert rebuilt.find_item("ACH_FIRST_STEP").desc.existing_text("russian") == "Пройдите обучающую главу.\nВторая строка."
        assert rebuilt.find_item("ACH_EMPTY_DESC").title.existing_text("russian") == "Молчаливый наблюдатель"
        # building over the original is refused; the original file is untouched
        refused = win.build_to_path(str(schema_path))
        assert refused["ok"] is False and refused["output"] is None
        assert schema_path.read_bytes() == demo_bytes

        # loading an invalid file fails cleanly and keeps the current project
        broken = tmp_path / "broken.bin"
        broken.write_bytes(b"\x00totally broken")
        assert win.load_schema(str(broken), quiet=True) is False
        assert win.project is not None and win.project.app_id == "999001"
        assert "Ошибка открытия схемы" in win.status_label.text()
    finally:
        win.dirty = False
        win.close()
        qapp.processEvents()


def test_gui_language_switch_and_games_list(qapp, tmp_path, demo_bytes):
    """Fake Steam tree: game list selection loads a schema; target language switch re-extracts."""
    root = tmp_path / "FakeSteam"
    stats = root / "appcache" / "stats"
    stats.mkdir(parents=True)
    (root / "steamapps").mkdir()
    (stats / "UserGameStatsSchema_999001.bin").write_bytes(demo_bytes)
    (stats / "UserGameStatsSchema_999888.bin").write_bytes(
        build_schema(
            app_id="999888",
            gamename="Second Synthetic Game",
            achievements=[{"name": "ACH_TWO", "title": {"english": "Two", "russian": "Два"}, "desc": {"english": "Second"}}],
        )
    )

    win = MainWindow(steam_root=str(root), startup_discover=False, theme="light", steam_api_key="", sgdb_api_key="", direct_cdn_icons=False)
    try:
        win.refresh_games()
        assert win.discovery is not None
        assert len(win.games) == 2
        assert win.games_list.count() == 2
        labels = [win.games_list.item(i).text() for i in range(2)]
        assert any("999001" in label and "Clockwork Citadel" in label for label in labels)
        assert any("999888" in label and "Second Synthetic Game" in label for label in labels)

        # game filter
        win.games_search.setText("999888")
        hidden = [win.games_list.item(i).isHidden() for i in range(2)]
        assert sum(1 for h in hidden if not h) == 1
        win.games_search.setText("")
        assert all(not win.games_list.item(i).isHidden() for i in range(2))

        # selecting a game loads its schema
        idx = [i for i in range(2) if "999888" in win.games_list.item(i).text()][0]
        win.games_list.setCurrentRow(idx)
        qapp.processEvents()
        assert win.project is not None and win.project.app_id == "999888"
        assert win.table.rowCount() == 1
        assert "Second Synthetic Game" in win.schema_label.text()

        # selecting the already loaded schema does not reset edits
        win.table.item(0, COL_TR_TITLE).setText("Два — изменено")
        assert win.project.item_by_key("ACH_TWO").title.translation == "Два — изменено"
        win.dirty = False

        # switch target language -> project re-extracted with the new language
        win.lang_target.setCurrentText("german")
        for _ in range(5):
            qapp.processEvents()
        assert win.project is not None
        assert win.project.target_language == "german"
        assert win.project_path is None
        # German text existed only for none of these fields -> translations reset to empty
        assert win.project.item_by_key("ACH_TWO").title.translation == ""
        assert win.table.item(0, COL_TR_TITLE).text() == ""
        assert "German" not in win.card_orig_section.text()  # card not selected / no stale text
        win.dirty = False
    finally:
        win.dirty = False
        win.close()
        qapp.processEvents()


def test_gui_legacy_fields_are_read_only(qapp, legacy_schema_path):
    win = MainWindow(startup_discover=False, theme="light", steam_api_key="", sgdb_api_key="", direct_cdn_icons=False)
    try:
        assert win.load_schema(legacy_schema_path, quiet=True) is True
        assert win.project is not None
        keys = [it.key for it in win.project.items]
        legacy_row = keys.index("ACH_LEGACY_ONE")
        modern_row = keys.index("ACH_MODERN_ONE")
        legacy_cell = win.table.item(legacy_row, COL_TR_TITLE)
        assert not (legacy_cell.flags() & Qt.ItemFlag.ItemIsEditable)
        assert "legacy" in legacy_cell.toolTip().lower()
        assert "legacy" in win.table.item(legacy_row, COL_STATUS).text()
        assert win.table.item(legacy_row, COL_ORIG_TITLE).text() == "Old Title"
        assert win.table.item(legacy_row, COL_TR_DESC).toolTip().lower().count("legacy") == 1
        modern_cell = win.table.item(modern_row, COL_TR_TITLE)
        assert modern_cell.flags() & Qt.ItemFlag.ItemIsEditable

        # even a programmatic setText on the legacy cell must not change project state
        legacy_cell.setText("Попытка перевода")
        qapp.processEvents()
        legacy = win.project.item_by_key("ACH_LEGACY_ONE")
        assert legacy.title.translation == ""
        assert legacy.title.legacy is True
        assert win.table.item(legacy_row, COL_TR_TITLE).text() == ""
        assert win.dirty is False

        win.table.selectRow(legacy_row)
        qapp.processEvents()
        assert "только для чтения" in win.card_tr_title.text()
        assert win.card_orig_title.text() == "Old Title"

        # editing the modern row works and builds while legacy is skipped
        win.table.item(modern_row, COL_TR_TITLE).setText("Современный заголовок")
        assert win.dirty is True
        data, report = win.build_current()
        assert data is not None and report["ok"] is True
        assert report["skipped_legacy"] == 0  # legacy slot had no requested text (empty) -> unchanged
        assert report["changed"] == 1
        rebuilt = SteamSchema(parse_kv_binary(data))
        assert rebuilt.find_item("ACH_MODERN_ONE").title.existing_text("russian") == "Современный заголовок"
        assert rebuilt.find_item("ACH_LEGACY_ONE").title.kind == "legacy_string"
    finally:
        win.dirty = False
        win.close()
        qapp.processEvents()


def test_gui_open_project_file(qapp, tmp_path, demo_bytes):
    schema_path = tmp_path / "UserGameStatsSchema_999001.bin"
    schema_path.write_bytes(demo_bytes)
    project = LocalizationProject.from_schema_bytes(demo_bytes, path=str(schema_path))
    project.item_by_key("ACH_FIRST_STEP").title.translation = "Сохранённый перевод"
    project.schema_path = str(schema_path)
    project_path = tmp_path / "saved_project.json"
    project.save(str(project_path))

    win = MainWindow(startup_discover=False, theme="light", steam_api_key="", sgdb_api_key="", direct_cdn_icons=False)
    try:
        assert win.load_project_dialog(str(project_path)) is True
        assert win.project is not None and win.project_path == str(project_path)
        assert win.table.item(0, COL_TR_TITLE).text() == "Сохранённый перевод"
        assert win.schema_path == str(schema_path)
        assert win.dirty is False
        # the loaded project is immediately buildable
        data, report = win.build_current()
        assert data is not None and report["ok"] is True and report["changed"] == 1
        rebuilt = SteamSchema(parse_kv_binary(data))
        assert rebuilt.find_item("ACH_FIRST_STEP").title.existing_text("russian") == "Сохранённый перевод"
        # saving writes back to the same file
        win.table.item(0, COL_TR_TITLE).setText("Изменено после загрузки")
        assert win.save_project() is True
        assert LocalizationProject.load(str(project_path)).item_by_key("ACH_FIRST_STEP").title.translation == "Изменено после загрузки"
    finally:
        win.dirty = False
        win.close()
        qapp.processEvents()


def test_gui_theme_switch_keeps_state(qapp, tmp_path, demo_bytes):
    schema_path = tmp_path / "UserGameStatsSchema_999001.bin"
    schema_path.write_bytes(demo_bytes)
    win = MainWindow(startup_discover=False, theme="light", steam_api_key="", sgdb_api_key="", direct_cdn_icons=False)
    win.resize(1500, 900)
    win.show()
    qapp.processEvents()
    try:
        assert win._theme_name == "light"
        assert win.act_theme.text() == "Тёмная тема"
        assert LIGHT["page_bg"] in win.styleSheet()
        assert win.load_schema(str(schema_path), quiet=True) is True
        win.table.item(0, COL_TR_TITLE).setText("Тёмная тема — проверка")
        win.table.selectRow(0)
        qapp.processEvents()
        empty_row = [it.key for it in win.project.items].index("ACH_EMPTY_DESC")
        assert win.table.item(empty_row, COL_TR_TITLE).background().color() == COLOR_MISSING

        win.toggle_theme()
        qapp.processEvents()
        assert win._theme_name == "dark"
        assert win.act_theme.text() == "Светлая тема"
        assert DARK["page_bg"] in win.styleSheet()
        # project, edits, selection and card survive the theme switch
        assert win.dirty is True
        assert win.project.item_by_key("ACH_FIRST_STEP").title.translation == "Тёмная тема — проверка"
        assert win.table.item(0, COL_TR_TITLE).text() == "Тёмная тема — проверка"
        assert win.table.item(empty_row, COL_TR_TITLE).background().color().name().lower() == DARK["missing_bg"].lower()
        assert win.card_status.property("state") == "changed"
        assert "Статус: частично; изменено" in win.card_status.text()
        # the design-system font is bundled and registered
        assert win.font().family() == "Montserrat"
        # toolbar primary action and about link exist
        assert win.toolbar.widgetForAction(win.act_install).property("variant") == "primary"
        assert win.btn_about.text() == "О программе"

        win.toggle_theme()
        qapp.processEvents()
        assert win._theme_name == "light"
        assert win.table.item(empty_row, COL_TR_TITLE).background().color() == COLOR_MISSING
        assert win.table.item(0, COL_TR_TITLE).text() == "Тёмная тема — проверка"
    finally:
        win.dirty = False
        win.close()
        qapp.processEvents()


def test_vector_icons_available(qapp):
    from achlocalizer.ui.icons import icon_names, icon_svg, make_icon

    expected = {
        "file-open", "folder-open", "folder", "save", "save-plus", "upload", "inbox",
        "package", "install", "rotate", "refresh", "moon", "sun", "info", "search", "check",
    }
    assert expected <= set(icon_names())
    for name in sorted(expected):
        svg = icon_svg(name, "#187148")
        assert svg.startswith("<svg") and 'viewBox="0 0 24 24"' in svg and 'stroke="#187148"' in svg
        icon = make_icon(name, "#121417", 18)
        assert not icon.isNull()
        pixmap = icon.pixmap(18, 18)
        assert not pixmap.isNull() and pixmap.width() >= 18
    with pytest.raises(KeyError):
        make_icon("no-such-icon", "#000000", 18)


def test_gui_local_artwork_and_achievement_icons(qapp, tmp_path, demo_bytes):
    from achlocalizer.ui.settings import SettingsDialog

    root = tmp_path / "FakeSteam"
    stats = root / "appcache" / "stats"
    stats.mkdir(parents=True)
    (root / "steamapps").mkdir()
    (stats / "UserGameStatsSchema_999001.bin").write_bytes(demo_bytes)
    libdir = root / "appcache" / "librarycache" / "999001"
    libdir.mkdir(parents=True)

    def save_img(path, width, height, color):
        pixmap = QPixmap(width, height)
        pixmap.fill(QColor(color))
        assert pixmap.save(str(path))

    save_img(libdir / "f0a1b2c3d4e5f6.jpg", 32, 32, "#26A66B")  # hash-named game icon
    save_img(libdir / "logo.png", 200, 80, "#FFFFFF")
    save_img(libdir / "library_hero.jpg", 640, 260, "#207A8B")
    save_img(libdir / "library_600x900.jpg", 300, 450, "#121417")
    artwork_root = tmp_path / "artwork"
    ach_dir = artwork_root / "999001" / "achievements"
    ach_dir.mkdir(parents=True)
    save_img(ach_dir / "ACH_FIRST_STEP.png", 64, 64, "#F15F2C")  # local icon by API name
    save_img(ach_dir / "alchemist.jpg", 64, 64, "#FBBB05")       # local icon by schema file name

    win = MainWindow(
        steam_root=str(root),
        startup_discover=False,
        theme="light",
        artwork_root=str(artwork_root),
        steam_api_key="",
        sgdb_api_key="",
        direct_cdn_icons=False,
    )
    win.resize(1600, 900)
    win.show()
    qapp.processEvents()
    try:
        win.refresh_games()
        qapp.processEvents()
        assert win.games_list.count() == 1
        game_item = win.games_list.item(0)
        assert not game_item.icon().isNull()
        assert not game_item.icon().pixmap(28, 28).isNull()

        win.games_list.setCurrentRow(0)
        qapp.processEvents()
        assert win.project is not None and win.project.app_id == "999001"

        # header card: hero picture as background + cover thumbnail + logo image
        assert win.header_card.art() is not None and not win.header_card.art().isNull()
        logo = win.header_logo.pixmap()
        assert logo is not None and not logo.isNull()
        assert not win.header_logo.isHidden()
        cover = win.header_cover.pixmap()
        assert cover is not None and not cover.isNull() and cover.width() == 44 and cover.height() == 66
        assert not win.header_cover.isHidden()

        # achievement icon by API name -> table cell and big card icon
        win.table.selectRow(0)
        qapp.processEvents()
        assert not win.table.item(0, COL_KEY).icon().isNull()
        assert win.card_icon.property("hasIcon") == "true"
        assert not win.card_icon.pixmap().isNull()
        # achievement icon by schema icon file name
        alch_row = [it.key for it in win.project.items].index("ACH_ALCHEMIST")
        assert not win.table.item(alch_row, COL_KEY).icon().isNull()
        # achievement without an icon -> placeholder medal in the card, no table icon
        empty_row = [it.key for it in win.project.items].index("ACH_EMPTY_DESC")
        win.table.selectRow(empty_row)
        qapp.processEvents()
        assert win.card_icon.property("hasIcon") == "false"
        assert win.table.item(empty_row, COL_KEY).icon().isNull()
        assert not win.card_icon.pixmap().isNull()

        # dark theme keeps artwork, icons and recolours placeholders
        win.toggle_theme()
        qapp.processEvents()
        assert win.header_card.art() is not None and not win.header_card.art().isNull()
        assert not win.table.item(0, COL_KEY).icon().isNull()
        assert not win.games_list.item(0).icon().isNull()
        assert win.card_icon.property("hasIcon") == "false"
        assert not win.card_icon.pixmap().isNull()

        # no network keys -> no background downloads are scheduled
        assert win._pending_icon_downloads == set()
        assert win._icon_meta == {}

        # settings dialog round-trips and strips values
        dialog = SettingsDialog(
            win, steam_api_key=" key1 ", sgdb_api_key="", artwork_root=str(artwork_root), tokens=DARK,
            direct_cdn=False, guard_autostart=True, guard_force_offline=False,
        )
        assert dialog.values() == ("key1", "")
        assert dialog.direct_cdn_enabled() is False
        assert dialog.guard_autostart_enabled() is True and dialog.guard_force_offline_enabled() is False
        dialog.steam_key_edit.setText("  abc  ")
        dialog.sgdb_key_edit.setText(" tok ")
        dialog.direct_cdn_check.setChecked(True)
        dialog.guard_force_offline_check.setChecked(True)
        dialog.guard_autostart_check.setChecked(False)
        assert dialog.values() == ("abc", "tok")
        assert dialog.direct_cdn_enabled() is True
        assert dialog.guard_autostart_enabled() is False and dialog.guard_force_offline_enabled() is True
        dialog.close()
    finally:
        win.dirty = False
        win.close()
        qapp.processEvents()


def test_python_m_achlocalizer_smoke(tmp_path, demo_schema_path):
    """``python -m achlocalizer --smoke-test`` must start, load the schema and exit 0."""
    import subprocess
    import sys

    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    env = os.environ.copy()
    env["QT_QPA_PLATFORM"] = "offscreen"
    src = os.path.join(root, "src")
    env["PYTHONPATH"] = src + os.pathsep + env.get("PYTHONPATH", "")
    ok = subprocess.run(
        [sys.executable, "-m", "achlocalizer", "--smoke-test", demo_schema_path],
        capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, timeout=120,
    )
    assert ok.returncode == 0, ok.stderr
    broken = tmp_path / "broken.bin"
    broken.write_bytes(b"\x00broken")
    bad = subprocess.run(
        [sys.executable, "-m", "achlocalizer", "--smoke-test", str(broken)],
        capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, timeout=120,
    )
    assert bad.returncode == 1, bad.stderr



def test_gui_auto_install_current(qapp, tmp_path, demo_bytes, monkeypatch):
    import achlocalizer.ui.app as ui_app
    from achlocalizer.core.backup import install_schema as real_install_schema

    schema_path = tmp_path / "UserGameStatsSchema_999001.bin"
    schema_path.write_bytes(demo_bytes)
    win = MainWindow(
        startup_discover=False, theme="light", steam_api_key="", sgdb_api_key="", direct_cdn_icons=False
    )
    try:
        assert win.load_schema(str(schema_path), quiet=True)
        win.table.selectRow(0)
        win.table.item(0, COL_TR_TITLE).setText("Авто-заголовок")
        win.table.item(0, COL_TR_DESC).setText("Авто-описание")
        assert win.dirty is True
        calls = []

        def fake_auto(data, target_path, app_id, **kwargs):
            calls.append({"data": data, "target": target_path, "app_id": app_id, "kwargs": kwargs})
            progress_cb = kwargs.get("progress")
            for message in ("Закрываем Steam…", "Готово"):
                if progress_cb is not None:
                    progress_cb(message)
            if open(target_path, "rb").read() == data:
                # already installed: like the real auto_install, do not rewrite
                return {
                    "ok": True, "final_state": "installed", "already_installed": True,
                    "install": {"ok": True, "skipped": "already_installed", "backup": None},
                    "steps": ["Закрываем Steam…", "Готово"], "warnings": [], "errors": [],
                    "was_running": True, "relaunch": True, "steam_started": True, "reapplied": 0,
                }
            inst = real_install_schema(data, target_path, app_id, kwargs.get("backup_root"))
            return {
                "ok": bool(inst.get("ok")),
                "final_state": "installed" if inst.get("ok") else "failed",
                "already_installed": False,
                "install": inst,
                "steps": ["Закрываем Steam…", "Готово"],
                "warnings": [], "errors": [], "was_running": True, "relaunch": True,
                "steam_started": True, "reapplied": 0,
            }

        monkeypatch.setattr(ui_app, "auto_install", fake_auto)
        progress = []
        res = win.auto_install_current(
            relaunch=True, guard_seconds=1.25, shutdown_timeout=9.0, launch_timeout=8.0,
            reapply_attempts=2, progress=progress.append,
        )
        assert res["ok"] is True and res["auto"]["final_state"] == "installed"
        assert len(calls) == 1
        assert calls[0]["kwargs"]["relaunch"] is True and calls[0]["kwargs"]["guard_seconds"] == 1.25
        assert calls[0]["kwargs"]["shutdown_timeout"] == 9.0 and calls[0]["kwargs"]["launch_timeout"] == 8.0
        assert calls[0]["kwargs"]["reapply_attempts"] == 2
        assert calls[0]["kwargs"]["offline"] is False
        assert os.path.normcase(calls[0]["target"]) == os.path.normcase(str(schema_path))
        assert calls[0]["app_id"] == "999001" and calls[0]["kwargs"]["backup_root"] is None
        assert progress == ["Закрываем Steam…", "Готово"]
        # installed file contains the translation
        installed = SteamSchema(parse_kv_binary(schema_path.read_bytes()))
        assert installed.find_item("ACH_FIRST_STEP").title.existing_text("russian") == "Авто-заголовок"
        # GUI adopted the installed schema as the new baseline
        assert win.dirty is False
        assert win.project.item_by_key("ACH_FIRST_STEP").title.translation == "Авто-заголовок"
        assert win.project.item_by_key("ACH_FIRST_STEP").title.changed is False
        assert "изменено" not in win.table.item(0, COL_STATUS).text()
        # the translation was registered in the guard store
        from achlocalizer.steam.guard import list_installed

        entries = list_installed()
        assert len(entries) == 1 and entries[0].app_id == "999001"
        assert entries[0].sha256 == hashlib.sha256(calls[0]["data"]).hexdigest()
        assert res.get("registered") and res["registered"]["app_id"] == "999001"

        # pressing install again when the translation is already in the schema still
        # runs the auto flow (no rewrite, but offline/relaunch/guard happen)
        res_again = win.auto_install_current(relaunch=True, offline=True, guard_seconds=0.01)
        assert calls[-1]["kwargs"]["offline"] is True
        assert res_again["ok"] is True and res_again["auto"]["already_installed"] is True
        assert res_again["auto"]["install"]["skipped"] == "already_installed"
        assert len(calls) == 2
        assert win.dirty is False

        # failure path: ok False, file untouched, project still dirty
        before = schema_path.read_bytes()

        def fake_fail(*a, **k):
            return {
                "ok": False, "final_state": "overwritten", "install": None, "steps": ["x"],
                "warnings": [], "errors": ["Схема перезаписана"], "reapplied": 3,
            }

        monkeypatch.setattr(ui_app, "auto_install", fake_fail)
        win.table.item(0, COL_TR_TITLE).setText("Ещё правка")
        res2 = win.auto_install_current(relaunch=True, guard_seconds=0.01)
        assert res2["ok"] is False and res2["auto"]["final_state"] == "overwritten"
        assert schema_path.read_bytes() == before
        assert win.dirty is True
    finally:
        win.dirty = False
        win.close()
        qapp.processEvents()


def test_gui_publish_to_catalog_dialog_and_bundle(qapp, tmp_path, demo_bytes):
    from achlocalizer.catalog import load_translation_file
    from achlocalizer.ui.publish import PublishDialog

    schema_path = tmp_path / "UserGameStatsSchema_999001.bin"
    schema_path.write_bytes(demo_bytes)
    win = MainWindow(startup_discover=False, theme="light", steam_api_key="", sgdb_api_key="", direct_cdn_icons=False)
    win.show()
    qapp.processEvents()
    try:
        assert win.act_publish.isEnabled() is False
        assert win.act_import_current.isEnabled() is False
        assert [a.text() for a in win.catalog_menu.actions()] == [
            "Опубликовать в каталог…",
            "Импортировать текущую локализацию…",
        ]
        assert win.load_schema(str(schema_path), quiet=True) is True
        assert win.act_publish.isEnabled() is True
        assert win.act_import_current.isEnabled() is True
        win.table.item(0, COL_TR_TITLE).setText("Первый шаг из GUI")

        catalog_root = tmp_path / "achlocalizer-catalog" / "catalog" / "v2"
        dlg = PublishDialog(
            win,
            app_id="999001",
            game="Clockwork Citadel",
            language="russian",
            default_dir=str(catalog_root),
            default_author="Тестер",
        )
        values = dlg.values()
        assert values["out_dir"] == str(catalog_root)
        assert values["version"] == "1.0.0" and values["license"] == "CC-BY-4.0"
        assert values["authors"] == ["Тестер"] and values["rebuild_index"] is True
        dlg.author_edit.setText("Иван, Пётр; Анна")
        assert dlg.values()["authors"] == ["Иван", "Пётр", "Анна"]

        result = win.publish_to_catalog(
            str(catalog_root),
            version="1.2.0",
            license="CC-BY-4.0",
            authors=["Тестер"],
            description="Проверка публикации",
        )
        assert result["ok"] is True
        assert result["rel_path"].replace("\\", "/") == "teams/default/games/999001.json"
        assert os.path.isfile(result["path"]) and os.path.isfile(result["index_path"])
        translation = load_translation_file(result["path"])
        assert translation["app_id"] == "999001" and translation["language"] == "russian"
        assert translation["version"] == "1.2.0" and translation["license"] == "CC-BY-4.0"
        assert translation["authors"] == ["Тестер"]
        assert translation["entries"]["ACH_FIRST_STEP"]["title"] == "Первый шаг из GUI"
        assert translation["description"] == "Проверка публикации"
        assert result["achievements"] == len(translation["entries"])
        index = result["index"]
        assert index["entries"][0]["sha256"] == result["sha256"]
        assert index["entries"][0]["app_id"] == "999001"

        # An existing unrelated file in the catalog folder must make index rebuild fail
        # without leaving a broken translation/index for the new item.
        (catalog_root / "teams" / "default" / "games").mkdir(parents=True, exist_ok=True)
        other = catalog_root / "teams" / "default" / "games" / "german.json"
        other.write_text("{bad json", encoding="utf-8")
        try:
            win.publish_to_catalog(str(catalog_root), version="1.3.0", authors=["Тестер"])
            raise AssertionError("expected index rebuild to fail on broken catalog")
        except Exception as exc:  # noqa: BLE001
            assert "german" in str(exc) or "валидац" in str(exc).lower() or "json" in str(exc).lower()
    finally:
        win.dirty = False
        win.close()
        qapp.processEvents()


def test_gui_import_current_localization_from_schema_and_catalog(qapp, tmp_path, demo_bytes):
    from achlocalizer.catalog import load_translation_file, translation_from_project, write_translation_file

    original_path = tmp_path / "UserGameStatsSchema_999001.bin"
    original_path.write_bytes(demo_bytes)
    # Build a localized schema with a distinctive translation for an initially empty field.
    seed = LocalizationProject.from_schema_bytes(demo_bytes, target_language="russian")
    seed.item_by_key("ACH_FIRST_STEP").title.translation = "Первый шаг (из схемы)"
    localized_bytes = seed.build(demo_bytes).data
    localized_path = tmp_path / "UserGameStatsSchema_999001_localized.bin"
    localized_path.write_bytes(localized_bytes)

    win = MainWindow(startup_discover=False, theme="light", steam_api_key="", sgdb_api_key="", direct_cdn_icons=False)
    win.show()
    qapp.processEvents()
    try:
        assert win.load_schema(str(original_path), quiet=True) is True
        assert win.project.item_by_key("ACH_FIRST_STEP").title.translation == ""

        report = win.import_localization_from_schema(str(localized_path))
        assert report["format"] == "schema" and report["app_id"] == "999001" and report["language"] == "russian"
        assert report["applied"] >= 1 and report["unchanged"] >= 1
        assert win.project.item_by_key("ACH_FIRST_STEP").title.translation == "Первый шаг (из схемы)"
        assert win.dirty is True
        assert win.table.item(0, COL_TR_TITLE).text() == "Первый шаг (из схемы)"
        assert report["unknown"] == []

        # Re-importing the same schema is idempotent.
        again = win.import_localization_from_schema(str(localized_path))
        assert again["applied"] == 0 and again["unchanged"] >= 1

        # Import a catalog translation file as well (via extension auto-detection).
        win.dirty = False
        from achlocalizer.localization.project import LocalizationProject as LP
        saved = tmp_path / "saved_project.json"
        LP.save(win.project, str(saved))
        try:
            win.import_localization_from_catalog(str(saved))
            raise AssertionError("project JSON must not be treated as a catalog translation")
        except ValueError as exc:
            assert "Открыть проект" in str(exc)

        catalog_root = tmp_path / "catalog" / "v1"
        win.project.item_by_key("ACH_FIRST_STEP").title.translation = "Первый шаг (из каталога)"
        pub = win.publish_to_catalog(str(catalog_root), version="2.0.0", authors=["Тестер"])
        catalog_file = pub["path"]

        fresh = MainWindow(startup_discover=False, theme="light", steam_api_key="", sgdb_api_key="", direct_cdn_icons=False)
        fresh.show()
        qapp.processEvents()
        try:
            assert fresh.load_schema(str(original_path), quiet=True) is True
            assert fresh.project.item_by_key("ACH_FIRST_STEP").title.translation == ""
            report = fresh.import_localization_file(catalog_file)
            assert report["format"] == "catalog" and report["app_id"] == "999001"
            assert report["language"] == "russian" and report["version"] == "2.0.0"
            assert report["applied"] >= 1
            assert fresh.project.item_by_key("ACH_FIRST_STEP").title.translation == "Первый шаг (из каталога)"
            assert fresh.dirty is True

            # Unknown IDs are reported, known entries still apply.
            data = load_translation_file(catalog_file)
            data["entries"]["NO_SUCH_ACH"] = {"title": "Лишний"}
            data["entries"]["ACH_FIRST_STEP"]["title"] = "Первый шаг (обновлённый)"
            extra = tmp_path / "catalog_extra.json"
            write_translation_file(str(extra), data)
            report = fresh.import_localization_file(str(extra))
            assert "NO_SUCH_ACH" in report["unknown"]
            assert fresh.project.item_by_key("ACH_FIRST_STEP").title.translation == "Первый шаг (обновлённый)"

            # Language mismatch is rejected without changing the project.
            other_lang = tmp_path / "german.json"
            de = translation_from_project(fresh.project, version="1.0.0", license="CC-BY-4.0", authors=["X"])
            de["language"] = "german"
            # rename / adjust via direct write (bypassing project target language)
            import json as _json
            other_lang.write_text(_json.dumps(de, ensure_ascii=False, indent=2), encoding="utf-8")
            before = fresh.project.item_by_key("ACH_FIRST_STEP").title.translation
            try:
                fresh.import_localization_from_catalog(str(other_lang))
                raise AssertionError("language mismatch must be rejected")
            except ValueError as exc:
                assert "Язык перевода" in str(exc)
            assert fresh.project.item_by_key("ACH_FIRST_STEP").title.translation == before
        finally:
            fresh.dirty = False
            fresh.close()
            qapp.processEvents()
    finally:
        win.dirty = False
        win.close()
        qapp.processEvents()
