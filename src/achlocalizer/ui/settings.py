"""Settings dialog: optional API keys for artwork providers and cache info."""

from __future__ import annotations

from typing import Any, Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFrame,
    QLabel,
    QLineEdit,
    QVBoxLayout,
    QWidget,
)

__all__ = ["SettingsDialog"]


class SettingsDialog(QDialog):
    """Edit optional Steam Web API / SteamGridDB keys.

    Local Steam artwork (covers, logos, game icons in ``appcache\\librarycache``)
    works without keys.  Keys are optional and stored only in local QSettings.
    """

    def __init__(
        self,
        parent: Optional[QWidget] = None,
        *,
        steam_api_key: str = "",
        sgdb_api_key: str = "",
        artwork_root: str = "",
        tokens: Optional[dict[str, Any]] = None,
        direct_cdn: bool = True,
        guard_autostart: bool = False,
        guard_force_offline: bool = False,
    ):
        super().__init__(parent)
        self.setWindowTitle("Настройки")
        self.setModal(True)
        self.setMinimumWidth(600)
        t = tokens or {}
        link_color = t.get("brand_text", "#187148")
        muted = t.get("muted", "#5F6772")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 20)
        layout.setSpacing(12)

        title = QLabel("Обложки, значки игр и иконки достижений")
        title.setObjectName("dialogTitle")
        title.setWordWrap(True)
        layout.addWidget(title)

        intro = QLabel(
            "Обложки, логотипы и значки игр подгружаются из локального кэша Steam (appcache\\librarycache) "
            "без интернета. Иконки достижений для современных схем можно скачивать напрямую с CDN Steam без ключа "
            "(флажок ниже). Ключи Steam Web API (любые схемы) и SteamGridDB (недостающие обложки/фон/логотипы/значки) "
            "необязательны, хранятся только на этом компьютере и передаются только соответствующему сервису."
        )
        intro.setObjectName("dialogText")
        intro.setWordWrap(True)
        layout.addWidget(intro)

        # --- Steam Web API ---
        steam_card = QFrame()
        steam_card.setObjectName("settingsCard")
        steam_layout = QVBoxLayout(steam_card)
        steam_layout.setContentsMargins(16, 14, 16, 14)
        steam_layout.setSpacing(6)
        steam_label = QLabel("STEAM WEB API · ИКОНКИ ДОСТИЖЕНИЙ")
        steam_label.setObjectName("sectionLabel")
        steam_layout.addWidget(steam_label)
        steam_caption = QLabel("Ключ Steam Web API (необязательно)")
        steam_caption.setObjectName("caption")
        steam_layout.addWidget(steam_caption)
        self.steam_key_edit = QLineEdit()
        self.steam_key_edit.setObjectName("apiKeyEdit")
        self.steam_key_edit.setPlaceholderText("Например, 0123456789ABCDEF0123456789ABCDEF")
        self.steam_key_edit.setClearButtonEnabled(True)
        self.steam_key_edit.setText(steam_api_key or "")
        self.steam_key_edit.setToolTip("Ключ бесплатный: steamcommunity.com/dev/apikey")
        steam_layout.addWidget(self.steam_key_edit)
        steam_hint = QLabel(
            f'Получить ключ: <a style="color:{link_color}" href="https://steamcommunity.com/dev/apikey">'
            "steamcommunity.com/dev/apikey</a>. Если поле пустое, используется переменная окружения "
            "<span style='color:" + muted + "'>STEAM_API_KEY</span>."
        )
        steam_hint.setObjectName("caption")
        steam_hint.setWordWrap(True)
        steam_hint.setOpenExternalLinks(True)
        steam_hint.setTextFormat(Qt.TextFormat.RichText)
        steam_layout.addWidget(steam_hint)
        self.direct_cdn_check = QCheckBox(
            "Без ключа: скачивать иконки достижений с CDN Steam (если в схеме есть имена файлов-хэшей)"
        )
        self.direct_cdn_check.setChecked(bool(direct_cdn))
        self.direct_cdn_check.setToolTip(
            "Работает для современных схем (например, 925950, 1448030, 1552350), где поле icon содержит имя файла вида "
            "<40 hex-символов>.jpg. Для старых схем вроде Portal 2 (620) нужен ключ Steam Web API. "
            "Снимите флажок, если не хотите сетевых запросов без ключа."
        )
        steam_layout.addSpacing(4)
        steam_layout.addWidget(self.direct_cdn_check)
        direct_hint = QLabel(
            "CDN Steam используется только для иконок достижений и только когда ключ Web API не задан; "
            "файлы кэшируются в папке ниже и больше не скачиваются."
        )
        direct_hint.setObjectName("caption")
        direct_hint.setWordWrap(True)
        steam_layout.addWidget(direct_hint)
        layout.addWidget(steam_card)

        # --- SteamGridDB ---
        sgdb_card = QFrame()
        sgdb_card.setObjectName("settingsCard")
        sgdb_layout = QVBoxLayout(sgdb_card)
        sgdb_layout.setContentsMargins(16, 14, 16, 14)
        sgdb_layout.setSpacing(6)
        sgdb_label = QLabel("STEAMGRIDDB · ОБЛОЖКИ, ФОН, ЛОГОТИПЫ, ЗНАЧКИ ИГР")
        sgdb_label.setObjectName("sectionLabel")
        sgdb_layout.addWidget(sgdb_label)
        sgdb_caption = QLabel("Токен SteamGridDB (необязательно)")
        sgdb_caption.setObjectName("caption")
        sgdb_layout.addWidget(sgdb_caption)
        self.sgdb_key_edit = QLineEdit()
        self.sgdb_key_edit.setObjectName("apiKeyEdit")
        self.sgdb_key_edit.setPlaceholderText("Токен из профиля SteamGridDB → Preferences → API")
        self.sgdb_key_edit.setClearButtonEnabled(True)
        self.sgdb_key_edit.setText(sgdb_api_key or "")
        self.sgdb_key_edit.setToolTip("Токен: steamgriddb.com/profile/preferences/api")
        sgdb_layout.addWidget(self.sgdb_key_edit)
        sgdb_hint = QLabel(
            f'Получить токен: <a style="color:{link_color}" href="https://www.steamgriddb.com/profile/preferences/api">'
            "steamgriddb.com/profile/preferences/api</a>. Переменная окружения "
            "<span style='color:" + muted + "'>STEAMGRIDDB_API_KEY</span>. "
            "Загруженные материалы предоставлены SteamGridDB."
        )
        sgdb_hint.setObjectName("caption")
        sgdb_hint.setWordWrap(True)
        sgdb_hint.setOpenExternalLinks(True)
        sgdb_hint.setTextFormat(Qt.TextFormat.RichText)
        sgdb_layout.addWidget(sgdb_hint)
        layout.addWidget(sgdb_card)

        # --- cache folder ---
        cache_card = QFrame()
        cache_card.setObjectName("settingsCard")
        cache_layout = QVBoxLayout(cache_card)
        cache_layout.setContentsMargins(16, 14, 16, 14)
        cache_layout.setSpacing(6)
        cache_label = QLabel("ЛОКАЛЬНЫЙ КЭШ МАТЕРИАЛОВ")
        cache_label.setObjectName("sectionLabel")
        cache_layout.addWidget(cache_label)
        path_label = QLabel(artwork_root or "—")
        path_label.setObjectName("dialogText")
        path_label.setWordWrap(True)
        path_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        cache_layout.addWidget(path_label)
        cache_hint = QLabel(
            "Свои иконки достижений можно положить в подпапку achievements внутри этой папки: "
            "имя файла — &lt;API_NAME&gt;.png (например, FROG_FAN.png) или имя файла из поля icon схемы. "
            "Скачанные обложки и иконки тоже хранятся здесь и работают потом без сети."
        )
        cache_hint.setObjectName("caption")
        cache_hint.setWordWrap(True)
        cache_layout.addWidget(cache_hint)
        layout.addWidget(cache_card)

        # --- persistent guard ---
        guard_card = QFrame()
        guard_card.setObjectName("settingsCard")
        guard_layout = QVBoxLayout(guard_card)
        guard_layout.setContentsMargins(16, 14, 16, 14)
        guard_layout.setSpacing(6)
        guard_label = QLabel("ХРАНИТЕЛЬ ПЕРЕВОДОВ")
        guard_label.setObjectName("sectionLabel")
        guard_layout.addWidget(guard_label)
        self.guard_autostart_check = QCheckBox("Запускать хранитель при входе в Windows (автозапуск, HKCU Run)")
        self.guard_autostart_check.setChecked(bool(guard_autostart))
        guard_layout.addWidget(self.guard_autostart_check)
        guard_autostart_hint = QLabel(
            "Хранитель работает в фоне: следит за установленными переводами и восстанавливает схему, "
            "если Steam её перезапишет. Установленные переводы хранятся в папке installed рядом с кэшем."
        )
        guard_autostart_hint.setObjectName("caption")
        guard_autostart_hint.setWordWrap(True)
        guard_layout.addWidget(guard_autostart_hint)
        self.guard_force_offline_check = QCheckBox(
            "Форсировать автономный режим Steam при каждом перезапуске (WantsOfflineMode=1 в loginusers.vdf)"
        )
        self.guard_force_offline_check.setChecked(bool(guard_force_offline))
        guard_layout.addWidget(self.guard_force_offline_check)
        guard_offline_hint = QLabel(
            "Пока Steam закрыт, хранитель выставляет WantsOfflineMode=1 (с резервной копией loginusers.vdf), "
            "поэтому каждый запуск Steam начинается в автономном режиме и не затирает перевод. Чтобы вернуться "
            "в онлайн, выберите в Steam «Перейти в онлайн»; при следующем перезапуске хранитель снова включит офлайн."
        )
        guard_offline_hint.setObjectName("caption")
        guard_offline_hint.setWordWrap(True)
        guard_layout.addWidget(guard_offline_hint)
        layout.addWidget(guard_card)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        save_btn = buttons.button(QDialogButtonBox.StandardButton.Save)
        cancel_btn = buttons.button(QDialogButtonBox.StandardButton.Cancel)
        if save_btn is not None:
            save_btn.setText("Сохранить")
            save_btn.setObjectName("primaryButton")
        if cancel_btn is not None:
            cancel_btn.setText("Отмена")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addSpacing(4)
        layout.addWidget(buttons)

    def values(self) -> tuple[str, str]:
        """Return ``(steam_api_key, steamgriddb_api_key)`` stripped of whitespace."""
        return self.steam_key_edit.text().strip(), self.sgdb_key_edit.text().strip()

    def direct_cdn_enabled(self) -> bool:
        """Whether keyless icon downloads from the Steam CDN are allowed."""
        return self.direct_cdn_check.isChecked()

    def guard_autostart_enabled(self) -> bool:
        """Whether the guard should be registered in Windows autostart."""
        return self.guard_autostart_check.isChecked()

    def guard_force_offline_enabled(self) -> bool:
        """Whether the guard should force Steam offline on every restart."""
        return self.guard_force_offline_check.isChecked()
