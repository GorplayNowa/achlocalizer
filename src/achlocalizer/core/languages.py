"""Steam language codes used in achievement schema localization maps.

The schema stores texts as ``{language_code: "text"}`` maps.  There is no
hard-coded list in the binary file: any key that is not metadata (``token``)
is a language slot.  This module only provides a human-friendly catalogue for
the user interface and validation; it never restricts which language can be
read or written.  In particular Russian is a first-class language here.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

__all__ = [
    "LanguageInfo",
    "LANGUAGES",
    "LANGUAGE_ALIASES",
    "normalize_language",
    "language_info",
    "language_label",
    "catalogue",
]

#: Metadata keys that live inside localization maps but are not languages.
NON_LANGUAGE_KEYS = frozenset({"token"})


@dataclass(frozen=True)
class LanguageInfo:
    code: str  # key used inside schema files (Steam API language name)
    native: str  # native name
    russian: str  # Russian name
    api: bool = True  # listed in Steam Web API GetSupportedLanguages
    note: str = ""

    def to_dict(self) -> dict:
        return {
            "code": self.code,
            "native": self.native,
            "russian": self.russian,
            "steam_api": self.api,
            "note": self.note,
        }


# Order roughly follows Steam's language list.
LANGUAGES: tuple[LanguageInfo, ...] = (
    LanguageInfo("arabic", "العربية", "Арабский"),
    LanguageInfo("bulgarian", "Български", "Болгарский"),
    LanguageInfo("schinese", "简体中文", "Китайский (упрощённый)"),
    LanguageInfo("tchinese", "繁體中文", "Китайский (традиционный)"),
    LanguageInfo("czech", "Čeština", "Чешский"),
    LanguageInfo("danish", "Dansk", "Датский"),
    LanguageInfo("dutch", "Nederlands", "Нидерландский"),
    LanguageInfo("english", "English", "Английский"),
    LanguageInfo("finnish", "Suomi", "Финский"),
    LanguageInfo("french", "Français", "Французский"),
    LanguageInfo("german", "Deutsch", "Немецкий"),
    LanguageInfo("greek", "Ελληνικά", "Греческий"),
    LanguageInfo("hungarian", "Magyar", "Венгерский"),
    LanguageInfo("indonesian", "Bahasa Indonesia", "Индонезийский"),
    LanguageInfo("italian", "Italiano", "Итальянский"),
    LanguageInfo("japanese", "日本語", "Японский"),
    LanguageInfo("koreana", "한국어", "Корейский"),
    LanguageInfo("norwegian", "Norsk", "Норвежский"),
    LanguageInfo("polish", "Polski", "Польский"),
    LanguageInfo("portuguese", "Português", "Португальский"),
    LanguageInfo("romanian", "Română", "Румынский"),
    LanguageInfo("russian", "Русский", "Русский"),
    LanguageInfo("spanish", "Español", "Испанский (Испания)"),
    LanguageInfo("swedish", "Svenska", "Шведский"),
    LanguageInfo("thai", "ไทย", "Тайский"),
    LanguageInfo("turkish", "Türkçe", "Турецкий"),
    LanguageInfo("ukrainian", "Українська", "Украинский"),
    LanguageInfo("vietnamese", "Tiếng Việt", "Вьетнамский"),
    LanguageInfo("brazilian", "Português do Brasil", "Португальский (Бразилия)"),
    LanguageInfo("latam", "Español (Latinoamérica)", "Испанский (Латинская Америка)"),
    # Seen in real schema files but not advertised by the Web API list.
    LanguageInfo("sc_schinese", "简体中文 (sc)", "Китайский (упрощённый, ключ sc_schinese)", api=False, note="Встречается в старых схемах"),
    LanguageInfo("LATAM", "Español (LATAM)", "Испанский (LATAM, ключ в верхнем регистре)", api=False, note="Регистр ключа как в схеме"),
)

_BY_CODE = {lang.code.lower(): lang for lang in LANGUAGES}

#: Short aliases accepted on the command line and in project files.
LANGUAGE_ALIASES: dict[str, str] = {
    "ru": "russian",
    "rus": "russian",
    "en": "english",
    "eng": "english",
    "uk": "ukrainian",
    "ua": "ukrainian",
    "de": "german",
    "fr": "french",
    "es": "spanish",
    "it": "italian",
    "pl": "polish",
    "pt": "portuguese",
    "pt-br": "brazilian",
    "ptbr": "brazilian",
    "zh": "schinese",
    "zh-cn": "schinese",
    "zh-tw": "tchinese",
    "ja": "japanese",
    "ko": "koreana",
    "tr": "turkish",
    "cs": "czech",
    "da": "danish",
    "nl": "dutch",
    "fi": "finnish",
    "hu": "hungarian",
    "no": "norwegian",
    "ro": "romanian",
    "sv": "swedish",
    "th": "thai",
    "vi": "vietnamese",
    "bg": "bulgarian",
    "el": "greek",
    "ar": "arabic",
    "id": "indonesian",
    "latam": "latam",
}


def normalize_language(value: str) -> str:
    """Return the canonical schema key for a user-supplied language code.

    Unknown values are returned unchanged (trimmed): the schema format allows
    any language key and the tool must not reject new Steam languages.
    """
    v = (value or "").strip()
    if not v:
        return v
    low = v.lower()
    if low in _BY_CODE:
        # Prefer the exact spelling used in the catalogue (matters for LATAM).
        return _BY_CODE[low].code
    if low in LANGUAGE_ALIASES:
        return LANGUAGE_ALIASES[low]
    return v


def language_info(code: str) -> Optional[LanguageInfo]:
    return _BY_CODE.get((code or "").lower())


def language_label(code: str) -> str:
    """Human label for a language key, e.g. ``russian`` -> ``Русский (russian)``."""
    info = language_info(code)
    if info is not None:
        return f"{info.russian} ({info.code})"
    return code


def catalogue() -> list[dict]:
    return [lang.to_dict() for lang in LANGUAGES]
