"""Optional Weblate REST API helper (tokens only from environment).

Uses the documented translation file endpoints:
    GET  {url}/api/translations/{project}/{component}/{language}/file/
    POST {url}/api/translations/{project}/{component}/{language}/file/

The token is read from ``WEBLATE_TOKEN`` (or passed in memory) and is never
written to project files, logs or CLI output.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
import uuid
from typing import Any, Optional

__all__ = ["WeblateError", "weblate_pull", "weblate_push"]


class WeblateError(RuntimeError):
    pass


def _api_base(base_url: str) -> str:
    url = (base_url or "").strip().rstrip("/")
    if not url:
        raise WeblateError("Не указан URL Weblate (--url или WEBLATE_URL)")
    return url


def _translation_url(base_url: str, project: str, component: str, language: str) -> str:
    base = _api_base(base_url)
    if not project or not component or not language:
        raise WeblateError("Нужны project-slug, component-slug и язык")
    quote = urllib.parse.quote
    return f"{base}/api/translations/{quote(project, safe='')}/{quote(component, safe='')}/{quote(language, safe='')}/file/"


def _token(value: Optional[str]) -> str:
    token = (value or os.environ.get("WEBLATE_TOKEN") or "").strip()
    if not token:
        raise WeblateError("Не задан токен Weblate: установите переменную окружения WEBLATE_TOKEN")
    return token


def weblate_pull(
    base_url: str,
    project: str,
    component: str,
    language: str,
    *,
    token: Optional[str] = None,
    timeout: float = 30.0,
) -> str:
    """Download the PO file of a translation from Weblate."""
    url = _translation_url(base_url, project, component, language)
    req = urllib.request.Request(
        url,
        headers={"Authorization": "Token " + _token(token), "Accept": "text/x-gettext-translation, text/plain, */*"},
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            data = response.read()
            if getattr(response, "status", 200) not in (200, 201):
                raise WeblateError(f"WeBlate вернул HTTP {getattr(response, 'status', '?')}")
    except urllib.error.HTTPError as exc:
        raise WeblateError(f"Ошибка Weblate API (HTTP {exc.code}) при скачивании файла") from exc
    except (urllib.error.URLError, OSError, TimeoutError) as exc:
        raise WeblateError(f"Не удалось обратиться к Weblate: {exc}") from exc
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise WeblateError("Weblate вернул файл не в UTF-8") from exc


def weblate_push(
    base_url: str,
    project: str,
    component: str,
    language: str,
    po_text: str,
    *,
    token: Optional[str] = None,
    filename: str = "achlocalizer.po",
    method: str = "translate",
    timeout: float = 30.0,
) -> dict[str, Any]:
    """Upload a PO file to Weblate (default ``method=translate``, no deletion)."""
    if method not in {"translate", "replace", "add", "suggest", "approve"}:
        raise WeblateError(f"Неподдерживаемый метод загрузки Weblate: {method!r}")
    url = _translation_url(base_url, project, component, language)
    boundary = "----achlocalizer" + uuid.uuid4().hex
    parts: list[bytes] = []
    for name, value in (("method", method), ("filename", filename)):
        parts.append(
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n{value}\r\n".encode("utf-8")
        )
    parts.append(
        (
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{filename}\"\r\n"
            "Content-Type: text/x-gettext-translation; charset=utf-8\r\n\r\n"
        ).encode("utf-8")
    )
    parts.append(po_text.encode("utf-8"))
    parts.append(f"\r\n--{boundary}--\r\n".encode("utf-8"))
    body = b"".join(parts)
    req = urllib.request.Request(
        url,
        data=body,
        headers={
            "Authorization": "Token " + _token(token),
            "Content-Type": f"multipart/form-data; boundary={boundary}",
            "Accept": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            raw = response.read().decode("utf-8", "replace")
            status = getattr(response, "status", 200)
            if status not in (200, 201):
                raise WeblateError(f"WeBlate вернул HTTP {status}")
            try:
                return {"status": status, "response": json.loads(raw) if raw.strip() else {}}
            except json.JSONDecodeError:
                return {"status": status, "response": raw[:500]}
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode("utf-8", "replace")[:300]
        except Exception:  # noqa: BLE001
            pass
        raise WeblateError(f"Ошибка Weblate API (HTTP {exc.code}) при загрузке файла: {detail}") from exc
    except (urllib.error.URLError, OSError, TimeoutError) as exc:
        raise WeblateError(f"Не удалось обратиться к Weblate: {exc}") from exc
