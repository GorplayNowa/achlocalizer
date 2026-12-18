"""Vector icons for the GUI (AchLocalizer design system).

The icons live in ``assets/ui/icons.svg`` as an SVG sprite (``<symbol>``
elements on a 24x24 grid, stroke = currentColor), mirroring the site's
``ui-icons.svg`` sprite.  At runtime a symbol is wrapped into a tiny SVG with
the colour of the active design token and rendered with ``QSvgRenderer`` into
crisp 1x/2x pixmaps, so icons are recoloured automatically for the light and
dark themes.
"""

from __future__ import annotations

import os
import sys
from functools import lru_cache
from typing import Optional
from xml.etree import ElementTree

from PySide6.QtCore import QByteArray, QRectF, Qt
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

__all__ = ["icon_names", "icon_svg", "make_icon"]

_SVG_NS = "http://www.w3.org/2000/svg"


def _asset_path(*parts: str) -> str:
    """Locate a bundled asset both in the source tree and in PyInstaller builds."""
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


def _serialize_fragment(element: ElementTree.Element) -> str:
    """Serialize an SVG element without namespace prefixes."""
    tag = element.tag.split("}", 1)[-1]
    attrs = []
    for key, value in element.attrib.items():
        key_local = key.split("}", 1)[-1]
        attrs.append(f'{key_local}="{value}"')
    children = "".join(_serialize_fragment(child) for child in element)
    attr_text = (" " + " ".join(attrs)) if attrs else ""
    if children:
        return f"<{tag}{attr_text}>{children}</{tag}>"
    return f"<{tag}{attr_text}/>"


@lru_cache(maxsize=1)
def _sprite() -> dict[str, str]:
    path = _asset_path("assets", "ui", "icons.svg")
    tree = ElementTree.parse(path)
    root = tree.getroot()
    symbols: dict[str, str] = {}
    for element in root:
        tag = element.tag.split("}", 1)[-1]
        if tag != "symbol":
            continue
        symbol_id = element.attrib.get("id", "")
        if not symbol_id:
            continue
        symbols[symbol_id] = "".join(_serialize_fragment(child) for child in element)
    return symbols


def icon_names() -> list[str]:
    return sorted(_sprite().keys())


def icon_svg(name: str, color: str, stroke_width: float = 1.8) -> str:
    """Return a complete SVG document for one icon symbol in the given colour."""
    symbols = _sprite()
    if name not in symbols:
        raise KeyError(f"Неизвестная иконка: {name!r} (доступны: {', '.join(sorted(symbols))})")
    return (
        f'<svg xmlns="{_SVG_NS}" viewBox="0 0 24 24" fill="none" stroke="{color}" '
        f'stroke-width="{stroke_width}" stroke-linecap="round" stroke-linejoin="round">'
        f"{symbols[name]}</svg>"
    )


@lru_cache(maxsize=512)
def _render_pixmap(name: str, color: str, size: int) -> QPixmap:
    renderer = QSvgRenderer(QByteArray(icon_svg(name, color).encode("utf-8")))
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    renderer.render(painter, QRectF(0, 0, size, size))
    painter.end()
    return pixmap


def make_icon(name: str, color: str, size: int = 18) -> QIcon:
    """Build a QIcon from the vector sprite in ``color`` at logical ``size`` px."""
    icon = QIcon()
    icon.addPixmap(_render_pixmap(name, color, size))
    hidpi = _render_pixmap(name, color, size * 2)
    hidpi.setDevicePixelRatio(2.0)
    icon.addPixmap(hidpi)
    return icon
