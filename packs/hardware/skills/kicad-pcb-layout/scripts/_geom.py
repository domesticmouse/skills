"""Shared pure-Python 2D geometry, board-side, QR keepout, and lazy ``pcbnew`` helpers.

Python 3.9+ stdlib-only leaf module imported by ``kicad_pcb_builder.py``,
``pcb_router.py``, and ``pcb_dfm_lint.py`` so there are zero top-level ``pcbnew``
imports and zero circular dependencies between layout scripts.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Any

QR_SIZE_MM = 5.0
QR_KEEPOUT_MARGIN_MM = 0.50


def normalize_board_sides(side: str) -> tuple[str, ...]:
    """Normalize a side token (``'F'``, ``'B'``, ``'both'``, layer names) to ``('F',)``, ``('B',)``, or ``('F', 'B')``."""
    s = side.strip().lower()
    if s in ("b", "back", "b.cu", "b.silks", "b.silkscreen"):
        return ("B",)
    if s in ("f", "front", "f.cu", "f.silks", "f.silkscreen"):
        return ("F",)
    if s in ("both", "fb", "bf", "all"):
        return ("F", "B")
    raise ValueError(f"Unsupported board side: {side!r} (expected 'B', 'F', or 'both')")


def qr_keepout_rect(
    x_mm: float,
    y_mm: float,
    *,
    size_mm: float = QR_SIZE_MM,
    margin_mm: float = QR_KEEPOUT_MARGIN_MM,
    centered: bool = False,
) -> tuple[float, float, float, float]:
    """Return ``(x0, y0, x1, y1)`` for a ``5 x 5 mm`` QR box expanded by ``±margin_mm``."""
    if centered:
        half = float(size_mm) * 0.5
        x0, y0, x1, y1 = x_mm - half, y_mm - half, x_mm + half, y_mm + half
    else:
        x0, y0, x1, y1 = (
            float(x_mm),
            float(y_mm),
            x_mm + float(size_mm),
            y_mm + float(size_mm),
        )
    m = float(margin_mm)
    return (round(x0 - m, 4), round(y0 - m, 4), round(x1 + m, 4), round(y1 + m, 4))


def point_in_polygon(
    x: float, y: float, polygon: Sequence[tuple[float, float]]
) -> bool:
    """Ray-casting point-in-polygon test."""
    n = len(polygon)
    if n < 3:
        return False
    inside = False
    j = n - 1
    for i in range(n):
        xi, yi = polygon[i]
        xj, yj = polygon[j]
        if ((yi > y) != (yj > y)) and (
            x < (xj - xi) * (y - yi) / ((yj - yi) or 1e-12) + xi
        ):
            inside = not inside
        j = i
    return inside


def point_to_segment_dist(
    px: float, py: float, ax: float, ay: float, bx: float, by: float
) -> float:
    """Euclidean distance from point *(px, py)* to closed segment *(ax, ay)*--*(bx, by)*."""
    dx, dy = bx - ax, by - ay
    seg_len2 = dx * dx + dy * dy
    if seg_len2 <= 1e-15:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / seg_len2))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def segments_intersect(
    a1: tuple[float, float],
    a2: tuple[float, float],
    b1: tuple[float, float],
    b2: tuple[float, float],
    *,
    include_touching: bool = True,
) -> bool:
    """Return True if segments *a1*--*a2* and *b1*--*b2* intersect.

    When *include_touching* is True (default), collinear overlaps and endpoint
    touches return True; when False, only proper crossings return True.
    """

    def _ccw(
        p: tuple[float, float], q: tuple[float, float], r: tuple[float, float]
    ) -> float:
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])

    def _on_seg(
        p: tuple[float, float], q: tuple[float, float], r: tuple[float, float]
    ) -> bool:
        return (
            min(p[0], r[0]) - 1e-9 <= q[0] <= max(p[0], r[0]) + 1e-9
            and min(p[1], r[1]) - 1e-9 <= q[1] <= max(p[1], r[1]) + 1e-9
        )

    d1 = _ccw(a1, a2, b1)
    d2 = _ccw(a1, a2, b2)
    d3 = _ccw(b1, b2, a1)
    d4 = _ccw(b1, b2, a2)
    if ((d1 > 0 and d2 < 0) or (d1 < 0 and d2 > 0)) and (
        (d3 > 0 and d4 < 0) or (d3 < 0 and d4 > 0)
    ):
        return True
    if not include_touching:
        return False
    if abs(d1) <= 1e-9 and _on_seg(a1, b1, a2):
        return True
    if abs(d2) <= 1e-9 and _on_seg(a1, b2, a2):
        return True
    if abs(d3) <= 1e-9 and _on_seg(b1, a1, b2):
        return True
    return bool(abs(d4) <= 1e-9 and _on_seg(b1, a2, b2))


def require_pcbnew() -> Any:
    """Lazily import ``pcbnew`` (only available under ``KICAD_PYTHON``)."""
    try:
        import pcbnew  # type: ignore
    except ImportError as exc:  # pragma: no cover - exercised under system python3
        raise RuntimeError(
            "pcbnew is unavailable in this Python interpreter. "
            "Run this script with KICAD_PYTHON (e.g., via kicad_hw.toolchain.run_kicad_python)."
        ) from exc
    return pcbnew


def mm_pt(x_mm: float, y_mm: float, pn: Any = None) -> Any:
    """Convert board millimeter coordinates to a ``pcbnew.VECTOR2I``."""
    if pn is None:
        pn = require_pcbnew()
    return pn.VECTOR2I(pn.FromMM(float(x_mm)), pn.FromMM(float(y_mm)))
