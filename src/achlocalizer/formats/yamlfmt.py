"""YAML export/import (optional format, requires PyYAML or ruamel.yaml)."""

from __future__ import annotations

import os
from typing import Any

from .jsonfmt import payload_from_data
from .model import TranslationFormatError

__all__ = ["yaml_available", "dumps_yaml", "export_yaml", "load_yaml"]


def _yaml_module():
    try:
        import yaml  # type: ignore
        return yaml
    except ImportError:
        pass
    try:
        from ruamel import yaml as ryaml  # type: ignore
        return ryaml
    except ImportError as exc:  # pragma: no cover - depends on environment
        raise TranslationFormatError(
            "Для работы с YAML установите PyYAML: pip install PyYAML"
        ) from exc


def yaml_available() -> bool:
    try:
        _yaml_module()
        return True
    except TranslationFormatError:
        return False


def dumps_yaml(project: Any) -> str:
    yaml = _yaml_module()
    if hasattr(yaml, "safe_dump"):
        return yaml.safe_dump(
            project.to_dict(),
            allow_unicode=True,
            sort_keys=False,
            default_flow_style=False,
            width=1000,
        )
    # ruamel fallback
    import io

    buf = io.StringIO()
    yaml.YAML().dump(project.to_dict(), buf)
    return buf.getvalue()


def export_yaml(project: Any, path: str) -> None:
    text = dumps_yaml(project)
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    os.replace(tmp, path)


def load_yaml(path: str) -> Any:
    yaml = _yaml_module()
    try:
        with open(path, "r", encoding="utf-8-sig") as fh:
            data = yaml.safe_load(fh)
    except OSError as exc:
        raise TranslationFormatError(f"Не удалось прочитать YAML-файл: {exc}") from exc
    except Exception as exc:  # yaml.YAMLError and friends
        raise TranslationFormatError(f"Некорректный YAML: {exc}") from exc
    if data is None:
        raise TranslationFormatError("YAML-файл пуст")
    return payload_from_data(data, fmt="yaml")
