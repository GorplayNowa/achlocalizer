"""Dialog for preparing a catalog publication bundle from the editor project."""

from __future__ import annotations

import os
import re
from typing import Any, Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

__all__ = ["PublishDialog"]


class PublishDialog(QDialog):
    """Collects catalog metadata and target folder for ``catalog-bundle``.

    The dialog only prepares a translation file in the catalog repository
    layout (``catalog/v2/teams/<profile>/games/<appid>.json``).  Commit/push and
    pull request remain explicit Git steps.
    """

    def __init__(
        self,
        parent: Optional[QWidget] = None,
        *,
        app_id: str = "",
        game: str = "",
        language: str = "",
        default_dir: str = "",
        default_author: str = "",
        version: str = "1.0.0",
        license: str = "CC-BY-4.0",
        description: str = "",
        tokens: Optional[dict[str, Any]] = None,
    ):
        super().__init__(parent)
        self.setWindowTitle("Публикация в общий каталог")
        self.setModal(True)
        self.setMinimumWidth(640)
        t = tokens or {}
        muted = t.get("muted", "#5F6772")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 20)
        layout.setSpacing(12)

        title = QLabel("Публикация перевода в общий каталог")
        title.setObjectName("dialogTitle")
        title.setWordWrap(True)
        layout.addWidget(title)

        intro = QLabel(
            "Будет создан файл перевода для репозитория achlocalizer-catalog без исходной схемы "
            "и без английских текстов. Укажите папку catalog/v2 (в клоне репозитория каталога)."
        )
        intro.setObjectName("dialogText")
        intro.setWordWrap(True)
        layout.addWidget(intro)

        card = QFrame()
        card.setObjectName("settingsCard")
        form = QFormLayout(card)
        form.setContentsMargins(16, 14, 16, 14)
        form.setHorizontalSpacing(14)
        form.setVerticalSpacing(10)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft)

        self.dir_edit = QLineEdit()
        self.dir_edit.setObjectName("apiKeyEdit")
        self.dir_edit.setClearButtonEnabled(True)
        self.dir_edit.setPlaceholderText("Путь к папке catalog/v2 репозитория achlocalizer-catalog")
        self.dir_edit.setText(default_dir or "")
        browse_btn = QPushButton("Обзор…")
        browse_btn.clicked.connect(self._choose_dir)
        dir_row = QHBoxLayout()
        dir_row.setContentsMargins(0, 0, 0, 0)
        dir_row.setSpacing(6)
        dir_row.addWidget(self.dir_edit, 1)
        dir_row.addWidget(browse_btn)
        dir_wrap = QWidget()
        dir_wrap.setLayout(dir_row)
        form.addRow("Папка catalog/v2", dir_wrap)

        self.game_edit = QLineEdit()
        self.game_edit.setObjectName("apiKeyEdit")
        self.game_edit.setText(game or "")
        self.game_edit.setPlaceholderText("Название игры")
        form.addRow("Игра", self.game_edit)

        self.version_edit = QLineEdit()
        self.version_edit.setObjectName("apiKeyEdit")
        self.version_edit.setText(version or "1.0.0")
        self.version_edit.setPlaceholderText("1.0.0")
        form.addRow("Версия перевода", self.version_edit)

        self.license_edit = QLineEdit()
        self.license_edit.setObjectName("apiKeyEdit")
        self.license_edit.setText(license or "CC-BY-4.0")
        self.license_edit.setPlaceholderText("CC-BY-4.0")
        form.addRow("Лицензия", self.license_edit)

        self.author_edit = QLineEdit()
        self.author_edit.setObjectName("apiKeyEdit")
        self.author_edit.setText(default_author or "")
        self.author_edit.setPlaceholderText("Ваше имя (несколько авторов — через запятую)")
        form.addRow("Авторы", self.author_edit)

        self.description_edit = QLineEdit()
        self.description_edit.setObjectName("apiKeyEdit")
        self.description_edit.setText(description or "")
        self.description_edit.setPlaceholderText("Необязательно: краткое описание перевода")
        form.addRow("Описание", self.description_edit)

        self.rebuild_check = QCheckBox("Пересобрать index.json в папке каталога")
        self.rebuild_check.setChecked(True)
        self.rebuild_check.setToolTip(
            "Индекс пересчитывается по всем файлам teams/<profile>/games/<appid>.json выбранной папки."
        )
        form.addRow("", self.rebuild_check)

        meta = QLabel(
            f"App ID: {app_id or '—'}  ·  язык: {language or '—'}"
        )
        meta.setObjectName("caption")
        meta.setStyleSheet(f"color: {muted};")
        form.addRow("", meta)
        layout.addWidget(card)

        note = QLabel(
            "После сохранения: проверьте каталог "
            "<span style='color:" + muted + "'>python tools/validate_catalog.py catalog/v2</span>, "
            "закоммитьте файл перевода и index.json и откройте pull request в ветку "
            "<b>community</b> репозитория achlocalizer-catalog. После одобрения перевод попадёт "
            "в ветку <b>release</b>, где CI подписывает и публикует каталог."
        )
        note.setObjectName("caption")
        note.setWordWrap(True)
        note.setTextFormat(Qt.TextFormat.RichText)
        layout.addWidget(note)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        publish_btn = buttons.button(QDialogButtonBox.StandardButton.Save)
        cancel_btn = buttons.button(QDialogButtonBox.StandardButton.Cancel)
        if publish_btn is not None:
            publish_btn.setText("Опубликовать…")
            publish_btn.setObjectName("primaryButton")
        if cancel_btn is not None:
            cancel_btn.setText("Отмена")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addSpacing(4)
        layout.addWidget(buttons)

    def _choose_dir(self) -> None:
        start = self.dir_edit.text().strip()
        chosen = QFileDialog.getExistingDirectory(
            self, "Выберите папку catalog/v2 репозитория каталога", start
        )
        if chosen:
            self.dir_edit.setText(os.path.normpath(chosen))

    def values(self) -> dict[str, Any]:
        raw_authors = self.author_edit.text().strip()
        authors = [part.strip() for part in re.split(r"[;,]", raw_authors) if part.strip()]
        return {
            "out_dir": self.dir_edit.text().strip(),
            "game": self.game_edit.text().strip(),
            "version": self.version_edit.text().strip() or "1.0.0",
            "license": self.license_edit.text().strip(),
            "authors": authors,
            "description": self.description_edit.text().strip(),
            "rebuild_index": self.rebuild_check.isChecked(),
        }

    def accept(self) -> None:  # noqa: D401 - Qt override
        values = self.values()
        if not values["out_dir"]:
            QMessageBox.warning(
                self,
                "Не указана папка каталога",
                "Укажите папку catalog/v2 репозитория achlocalizer-catalog.",
            )
            self.dir_edit.setFocus()
            return
        if not values["version"]:
            QMessageBox.warning(self, "Не указана версия", "Укажите версию перевода, например 1.0.0.")
            self.version_edit.setFocus()
            return
        super().accept()
