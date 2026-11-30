"""Window geometry and per-user settings for the GUI."""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Mapping
from pathlib import Path, PureWindowsPath

DEFAULT_WIDTH = 860
DEFAULT_HEIGHT = 900
MIN_WIDTH = 560
MIN_HEIGHT = 520
SCREEN_FRACTION = 0.90
APP_NAME = "InvoiceExtractor"


def settings_dir(
    environ: Mapping[str, str] | None = None,
    platform: str | None = None,
    home: Path | str | None = None,
) -> Path:
    environ = os.environ if environ is None else environ
    windows = (platform or sys.platform).startswith("win")
    base = environ.get("APPDATA" if windows else "XDG_CONFIG_HOME")
    if base and (
        Path(base).is_absolute() or (windows and PureWindowsPath(base).is_absolute())
    ):
        return Path(base) / APP_NAME
    user_home = Path.home() if home is None else Path(home)
    config = user_home / "AppData" / "Roaming" if windows else user_home / ".config"
    return config / APP_NAME


def minimum_size(screen_w: int, screen_h: int) -> tuple[int, int]:
    return min(MIN_WIDTH, screen_w), min(MIN_HEIGHT, screen_h)


def _centered(width: int, height: int, screen_w: int, screen_h: int) -> dict[str, int]:
    x = max(0, (screen_w - width) // 2)
    y = max(0, (screen_h - height) // 2)
    return dict(x=x, y=y, width=width, height=height)


def default_geometry(screen_w: int, screen_h: int) -> dict[str, int]:
    min_w, min_h = minimum_size(screen_w, screen_h)
    width = max(min_w, min(DEFAULT_WIDTH, int(screen_w * SCREEN_FRACTION)))
    height = max(min_h, min(DEFAULT_HEIGHT, int(screen_h * SCREEN_FRACTION)))
    return _centered(width, height, screen_w, screen_h)


def validate_geometry(data: object, screen_w: int, screen_h: int) -> dict[str, int] | None:
    """Fit a saved window to this screen, re-centering oversized windows if needed."""
    if not isinstance(data, Mapping):
        return None
    geometry: dict[str, int] = {}
    for key in ("x", "y", "width", "height"):
        value = data.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        if isinstance(value, float) and not value.is_integer():
            return None
        # Tk uses signed integer pixel coordinates.
        if not -(2**31) <= value < 2**31:
            return None
        geometry[key] = int(value)

    x, y = geometry["x"], geometry["y"]
    saved_w, saved_h = geometry["width"], geometry["height"]
    if saved_w < 1 or saved_h < 1:
        return None
    min_w, min_h = minimum_size(screen_w, screen_h)
    width = min(screen_w, max(saved_w, min_w))
    height = min(screen_h, max(saved_h, min_h))
    visible_top = min(x + min(saved_w, width), screen_w) - max(x, 0)
    top_reachable = visible_top >= min(80, saved_w, screen_w)
    y_reachable = -40 <= y <= max(0, screen_h - 80) and y + saved_h > 0
    if not (top_reachable and y_reachable):
        if saved_w > screen_w or saved_h > screen_h:
            return _centered(width, height, screen_w, screen_h)
        return None
    x = max(0, min(x, screen_w - width))
    y = max(0, min(y, screen_h - height))
    return dict(x=x, y=y, width=width, height=height)


def load_geometry(path: Path, screen_w: int, screen_h: int) -> dict[str, int] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return None
    return validate_geometry(data, screen_w, screen_h)


def save_geometry(path: Path, x: int, y: int, width: int, height: int) -> None:
    data = dict(x=int(x), y=int(y), width=int(width), height=int(height))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data) + "\n", encoding="utf-8")


def geometry_string(g: Mapping[str, int]) -> str:
    return f"{g['width']}x{g['height']}{g['x']:+d}{g['y']:+d}"
