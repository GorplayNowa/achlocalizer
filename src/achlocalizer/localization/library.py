"""Team translation library (workspace) for AchLocalizer.

One library belongs to one translation team/profile and covers all games of
that team at once.  Only translated/changed fields (and only games that have
at least one such field) are persisted; original texts and Steam schemas are
never copied into the library file.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from typing import Any, Iterable, Optional

from ..catalog import (
    PROFILE_FORMAT,
    PROFILE_FORMAT_VERSION,
    build_catalog_index,
    normalize_translation,
    write_catalog_index,
    write_translation_file,
)
from ..core.backup import atomic_write, sha256_bytes
from ..core.schema import parse_kv_binary, SteamSchema
from .project import LocalizationProject

LIBRARY_FORMAT = "achlocalizer-library"
LIBRARY_FORMAT_VERSION = 1


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


class TranslationLibrary:
    def __init__(
        self,
        profile_id: str,
        team: str,
        language: str = "russian",
        source_language: str = "english",
        *,
        created_at: Optional[str] = None,
        description: str = "",
        license: str = "",
        rules_url: str = "",
        glossary_url: str = "",
        games: Optional[dict[str, dict[str, Any]]] = None,
    ) -> None:
        self.profile_id = profile_id
        self.team = team
        self.language = language
        self.source_language = source_language
        self.created_at = created_at or _now_iso()
        self.description = description
        self.license = license
        self.rules_url = rules_url
        self.glossary_url = glossary_url
        self.games: dict[str, dict[str, Any]] = games or {}

    # -- persistence ----------------------------------------------------
    def to_dict(self) -> dict[str, Any]:
        games: dict[str, Any] = {}
        for app_id in sorted(self.games):
            game = self.games[app_id]
            entries = game.get("entries") or {}
            clean = {k: dict(v) for k, v in entries.items() if v.get("title") or v.get("description")}
            if not clean:
                continue
            item: dict[str, Any] = {"game": game.get("game", ""), "entries": clean}
            if game.get("updated_at"):
                item["updated_at"] = game["updated_at"]
            if game.get("schema_sha256"):
                item["schema_sha256"] = game["schema_sha256"]
            games[str(app_id)] = item
        return {
            "format": LIBRARY_FORMAT,
            "format_version": LIBRARY_FORMAT_VERSION,
            "profile": {
                "id": self.profile_id,
                "team": self.team,
                "language": self.language,
                "source_language": self.source_language,
                "created_at": self.created_at,
                "description": self.description,
                "license": self.license,
                "rules_url": self.rules_url,
                "glossary_url": self.glossary_url,
            },
            "games": games,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "TranslationLibrary":
        if not isinstance(data, dict) or data.get("format") != LIBRARY_FORMAT:
            raise ValueError("Это не файл библиотеки AchLocalizer (achlocalizer-library)")
        if int(data.get("format_version") or 0) != LIBRARY_FORMAT_VERSION:
            raise ValueError("Неподдерживаемая версия библиотеки")
        profile = data.get("profile") or {}
        lib = cls(
            profile_id=str(profile.get("id") or ""),
            team=str(profile.get("team") or ""),
            language=str(profile.get("language") or "russian"),
            source_language=str(profile.get("source_language") or "english"),
            created_at=str(profile.get("created_at") or "") or None,
            description=str(profile.get("description") or ""),
            license=str(profile.get("license") or ""),
            rules_url=str(profile.get("rules_url") or ""),
            glossary_url=str(profile.get("glossary_url") or ""),
        )
        games = data.get("games") or {}
        for app_id, game in games.items():
            entries: dict[str, dict[str, str]] = {}
            for key, value in (game.get("entries") or {}).items():
                if not isinstance(value, dict):
                    continue
                entry: dict[str, str] = {}
                if isinstance(value.get("title"), str) and value["title"].strip():
                    entry["title"] = value["title"]
                if isinstance(value.get("description"), str) and value["description"].strip():
                    entry["description"] = value["description"]
                if entry:
                    entries[str(key)] = entry
            if entries:
                lib.games[str(app_id)] = {
                    "game": str(game.get("game") or ""),
                    "updated_at": str(game.get("updated_at") or ""),
                    "schema_sha256": str(game.get("schema_sha256") or ""),
                    "entries": entries,
                }
        return lib

    def save(self, path: str) -> None:
        text = json.dumps(self.to_dict(), ensure_ascii=False, indent=2) + "\n"
        atomic_write(path, text.encode("utf-8"))

    @classmethod
    def load(cls, path: str) -> "TranslationLibrary":
        with open(path, "r", encoding="utf-8-sig") as fh:
            data = json.load(fh)
        return cls.from_dict(data)

    # -- working with games ---------------------------------------------
    def game_entries(self, app_id: str) -> dict[str, dict[str, str]]:
        return self.games.get(str(app_id), {}).get("entries", {})

    def set_game_from_project(self, project: LocalizationProject) -> int:
        """Store only non-empty changed translations from a working project."""
        entries: dict[str, dict[str, str]] = {}
        for item in project.items:
            entry: dict[str, str] = {}
            for field_name, state in item.fields():
                if not state.translatable:
                    continue
                value = state.translation
                if not value.strip():
                    continue
                if not state.changed:
                    continue
                entry[field_name] = value
            if entry:
                entries[item.key] = entry
        app_id = str(project.app_id)
        if entries:
            self.games[app_id] = {
                "game": project.gamename or f"App {app_id}",
                "updated_at": _now_iso(),
                "schema_sha256": project.schema_sha256,
                "entries": entries,
            }
        else:
            self.games.pop(app_id, None)
        return len(entries)

    def load_project_into(self, project: LocalizationProject) -> int:
        """Apply stored translations from the library to an open working project."""
        entries = self.game_entries(project.app_id)
        if not entries:
            return 0
        changed = 0
        for item in project.items:
            entry = entries.get(item.key)
            if not entry:
                continue
            for field_name, state in item.fields():
                if field_name in entry and state.translatable:
                    if state.translation != entry[field_name]:
                        state.translation = entry[field_name]
                        changed += 1
        return changed

    def open_game(self, app_id: str, schema_path: str) -> LocalizationProject:
        with open(schema_path, "rb") as fh:
            raw = fh.read()
        schema = SteamSchema(parse_kv_binary(raw), app_id=str(app_id) if app_id else None, path=schema_path)
        project = LocalizationProject.from_schema(
            schema,
            raw_bytes=raw,
            source_language=self.source_language,
            target_language=self.language,
        )
        self.load_project_into(project)
        return project

    # -- catalog v2 publication -----------------------------------------
    def profile_dict(self) -> dict[str, Any]:
        return {
            "format": PROFILE_FORMAT,
            "format_version": PROFILE_FORMAT_VERSION,
            "id": self.profile_id,
            "team": self.team,
            "language": self.language,
            "created_at": self.created_at,
            "description": self.description,
            "license": self.license,
            "rules_url": self.rules_url,
            "glossary_url": self.glossary_url,
        }

    def build_translation(self, app_id: str, *, version: str = "1.0.0", updated_at: Optional[str] = None) -> dict[str, Any]:
        game = self.games[str(app_id)]
        data = {
            "format": "achlocalizer-translation",
            "format_version": 2,
            "app_id": str(app_id),
            "game": game.get("game") or f"App {app_id}",
            "language": self.language,
            "profile_id": self.profile_id,
            "team": self.team,
            "source_language": self.source_language,
            "version": version,
            "updated_at": updated_at or game.get("updated_at") or _now_iso(),
            "authors": [self.team] if self.team else [],
            "license": self.license,
            "schema_sha256": [game["schema_sha256"]] if game.get("schema_sha256") else [],
            "entries": game["entries"],
        }
        if self.description:
            data["description"] = self.description
        return normalize_translation(data)

    def publish_catalog(self, catalog_root: str, *, version: str = "1.0.0") -> dict[str, Any]:
        root = os.path.abspath(catalog_root)
        team_dir = os.path.join(root, "teams", self.profile_id)
        os.makedirs(os.path.join(team_dir, "games"), exist_ok=True)
        profile_path = os.path.join(team_dir, "profile.json")
        atomic_write(profile_path, (json.dumps(self.profile_dict(), ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
        written = []
        for app_id in sorted(self.games):
            translation = self.build_translation(app_id, version=version)
            out = os.path.join(team_dir, "games", f"{app_id}.json")
            write_translation_file(out, translation)
            written.append({"app_id": app_id, "path": out, "entries": len(translation["entries"])})
        index = write_catalog_index(root)
        return {"ok": True, "catalog": root, "profile_id": self.profile_id, "games": len(written), "files": written, "index": index}
