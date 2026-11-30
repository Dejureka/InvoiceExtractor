from __future__ import annotations

import json
import sys
from pathlib import Path
from types import MappingProxyType

import pytest

from invoice_extractor.gui_window import (
    default_geometry,
    geometry_string,
    load_geometry,
    save_geometry,
    settings_dir,
    validate_geometry,
)


@pytest.mark.parametrize("screen, expected", [
    ((1920, 1080), (632, 160, 655, 760)),
    ((1366, 768), (355, 38, 655, 691)),
    ((800, 600), (72, 30, 655, 540)),
    ((600, 550), (20, 15, 560, 520)),
    ((480, 320), (0, 0, 480, 320)),
])
def test_default_geometry(screen, expected):
    x, y, width, height = expected
    assert default_geometry(*screen) == dict(x=x, y=y, width=width, height=height)


@pytest.mark.parametrize("data", [None, [], "860", {}, {"width": 860}])
def test_invalid_geometry_object(data):
    assert validate_geometry(data, 1920, 1080) is None


@pytest.mark.parametrize("key, value", [
    ("x", False), ("y", True), ("width", True), ("width", "860"),
    ("x", None), ("height", []), ("y", 1.5), ("width", float("nan")),
    ("height", float("inf")), ("width", 0), ("width", -5), ("height", -1),
    ("width", 10**100),
])
def test_invalid_geometry_field(key, value):
    data = dict(x=100, y=80, width=860, height=900)
    data[key] = value
    assert validate_geometry(data, 1920, 1080) is None


def test_saved_geometry_accepts_integral_numbers():
    data = MappingProxyType(dict(x=100.0, y=80.0, width=860.0, height=900.0))
    result = validate_geometry(data, 1920, 1080)
    assert result == data
    assert all(type(value) is int for value in result.values())


@pytest.mark.parametrize("x, y", [
    (5000, 80), (-900, 80), (100, -2000), (100, 1080),
    (-781, 0), (1841, 0), (0, -41), (0, 1001),
])
def test_unreachable_title_bar(x, y):
    data = dict(x=x, y=y, width=860, height=900)
    assert validate_geometry(data, 1920, 1080) is None


@pytest.mark.parametrize("x, y", [(-100, 0), (0, -30)])
def test_completely_hidden_small_window(x, y):
    data = dict(x=x, y=y, width=50, height=20)
    assert validate_geometry(data, 1920, 1080) is None


@pytest.mark.parametrize("x, y, expected_x, expected_y", [
    (1100, 200, 1060, 180), (-780, -40, 0, 0), (1840, 1000, 1060, 180),
])
def test_partly_visible_window_is_moved_onto_screen(x, y, expected_x, expected_y):
    data = dict(x=x, y=y, width=860, height=900)
    assert validate_geometry(data, 1920, 1080) == dict(
        x=expected_x, y=expected_y, width=860, height=900,
    )


@pytest.mark.parametrize("screen, saved, expected", [
    ((1366, 768), (50, 30, 1200, 1100), (50, 0, 1200, 768)),
    ((1366, 768), (1800, 30, 1200, 1100), (83, 0, 1200, 768)),
    ((1366, 768), (0, 0, 3840, 2160), (0, 0, 1366, 768)),
    ((1366, 768), (10, 5, 1340, 750), (10, 5, 1340, 750)),
    ((800, 600), (10, 5, 1, 1), (10, 5, 560, 520)),
    ((480, 320), (0, 0, 400, 300), (0, 0, 480, 320)),
])
def test_saved_size_limits(screen, saved, expected):
    keys = ("x", "y", "width", "height")
    assert validate_geometry(dict(zip(keys, saved)), *screen) == dict(zip(keys, expected))


@pytest.mark.parametrize("platform, variable, supplied, expected", [
    ("win32", "APPDATA", "roaming", "roaming"),
    ("win32", "APPDATA", None, "home/AppData/Roaming"),
    ("linux", "XDG_CONFIG_HOME", None, "home/.config"),
    ("linux", "XDG_CONFIG_HOME", "xdg", "xdg"),
])
def test_settings_dir(platform, variable, supplied, expected, tmp_path, monkeypatch):
    portable = tmp_path / "portable"
    portable.mkdir()
    monkeypatch.chdir(portable)
    monkeypatch.setattr(sys, "executable", str(portable / "InvoiceExtractor.exe"))
    monkeypatch.setattr(sys, "platform", platform)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path / "home"))
    if supplied:
        monkeypatch.setenv(variable, str(tmp_path / supplied))
    else:
        monkeypatch.delenv(variable, raising=False)

    assert settings_dir() == tmp_path / expected / "InvoiceExtractor"


def test_relative_config_path_falls_back_to_home(tmp_path):
    assert settings_dir({"XDG_CONFIG_HOME": "relative"}, "linux", tmp_path) == (
        tmp_path / ".config" / "InvoiceExtractor"
    )


def test_load_missing_geometry_leaves_directory_missing(tmp_path):
    path = tmp_path / "absent" / "window.json"
    assert load_geometry(path, 1920, 1080) is None
    assert not path.parent.exists()


@pytest.mark.parametrize("contents", [
    b"not json", b"\xff", b'{"width":860}', b'{"x":5000,"y":0,"width":860,"height":900}',
])
def test_load_invalid_geometry(tmp_path, contents):
    path = tmp_path / "window.json"
    path.write_bytes(contents)
    assert load_geometry(path, 1920, 1080) is None
    assert path.read_bytes() == contents


def test_load_unreadable_geometry(tmp_path):
    path = tmp_path / "window.json"
    path.mkdir()
    assert load_geometry(path, 1920, 1080) is None


def test_save_and_load_geometry(tmp_path, monkeypatch):
    cwd = tmp_path / "cwd"
    cwd.mkdir()
    monkeypatch.chdir(cwd)
    path = tmp_path / "settings" / "InvoiceExtractor" / "window.json"
    data = dict(x=50, y=30, width=1200, height=1100)
    save_geometry(path, **data)
    assert json.loads(path.read_text(encoding="utf-8")) == data
    assert load_geometry(path, 1366, 768) == dict(x=50, y=0, width=1200, height=768)
    assert list(cwd.iterdir()) == []


def test_geometry_string():
    assert geometry_string(dict(x=100, y=80, width=860, height=900)) == "860x900+100+80"
