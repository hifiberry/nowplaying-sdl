"""Tests of the settings, the cover cache, the screensaver and the layout."""

import pytest
import sdl2.sdlttf as sdlttf

from nowplaying_sdl import coverart, renderer, screensaver, ui
from nowplaying_sdl.config import Config


@pytest.fixture
def config(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(Config, "SYSTEM_CONFIG", str(tmp_path / "missing.conf"))

    def load(text):
        path = tmp_path / "test.conf"
        path.write_text(text)
        return Config(str(path))

    return load


def test_defaults_without_a_file(config):
    settings = Config()
    assert settings.get("api_url") == "http://localhost:1080/api"
    assert settings.get_float("poll_interval") == 2.0
    assert settings.get_int("rotation", "display") == 0
    assert settings.get_bool("circle", "ui") is False
    assert settings.get_int("off", "screensaver") == 600


def test_the_file_wins_over_the_defaults(config):
    settings = config("[nowplaying]\napi_url = http://player/api\n"
                      "[display]\nrotation = 90\n[ui]\ncircle = yes\n")
    assert settings.get("api_url") == "http://player/api"
    assert settings.get_int("rotation", "display") == 90
    assert settings.get_bool("circle", "ui") is True
    assert settings.get_bool("portrait", "ui") is False


def test_a_broken_file_or_value_falls_back(config):
    assert config("no section").get("api_url") == "http://localhost:1080/api"
    assert config("[nowplaying]\npoll_interval = x\n").get_float("poll_interval") == 2.0


def test_covers_are_downloaded_once(tmp_path):
    source = tmp_path / "cover.jpg"
    source.write_bytes(b"picture")
    cache = coverart.CoverArtCache(str(tmp_path / "cache"))
    path = cache.get_cover(source.as_uri())
    assert path.endswith(".jpg")
    source.unlink()
    assert cache.get_cover(source.as_uri()) == path
    with open(path, "rb") as file:
        assert file.read() == b"picture"
    cache.clear_cache()
    assert cache.get_cover(source.as_uri()) is None
    assert cache.get_cover(None) is None


@pytest.fixture
def saver(tmp_path, monkeypatch):
    """A screensaver with a fake backlight and a clock that the test sets."""
    backlight = tmp_path / "brightness"
    backlight.write_text("")
    monkeypatch.setattr(screensaver.glob, "glob", lambda pattern: [str(backlight)])
    now = [1000.0]
    monkeypatch.setattr(screensaver.time, "time", lambda: now[0])
    saver = screensaver.Screensaver(dimming_timeout=60, off_timeout=600)

    def after(seconds, playing=False):
        now[0] += seconds
        saver.update(is_playing=playing)
        return int(backlight.read_text())

    saver.after = after
    return saver


def test_dims_and_then_turns_off(saver):
    assert saver.after(0) == 16
    assert saver.after(59) == 16
    assert saver.after(1) == 5
    assert saver.after(540) == 0
    saver.reset_activity()
    assert saver.after(0) == 16


def test_stays_on_while_playing(saver):
    assert saver.after(1000, playing=True) == 16
    assert saver.after(59) == 16
    assert saver.after(1) == 5


def test_works_without_a_backlight(monkeypatch):
    monkeypatch.setattr(screensaver.glob, "glob", lambda pattern: [])
    saver = screensaver.Screensaver()
    assert not saver.is_enabled()
    assert saver.update() == 16


@pytest.mark.parametrize("rotation, position", [
    (0, (10, 20)), (90, (430, 10)), (180, (760, 430)), (270, (20, 760))])
def test_rotates_positions(rotation, position):
    assert renderer.transform_coordinates(10, 20, 30, 30, 800, 480, rotation) == position


@pytest.fixture(scope="module")
def font():
    assert sdlttf.TTF_Init() == 0
    path = ui.get_resource_path("fonts/MaterialIcons-Regular.ttf")
    font = sdlttf.TTF_OpenFont(path.encode(), 20)
    assert font
    yield font
    sdlttf.TTF_CloseFont(font)
    sdlttf.TTF_Quit()


def width(font, text):
    import ctypes
    w, h = ctypes.c_int(), ctypes.c_int()
    sdlttf.TTF_SizeText(font, text.encode(), w, h)
    return w.value


def test_wraps_and_shortens_text(font):
    text = "one two three four five six seven eight"
    limit = width(font, "one two three")
    lines = renderer.wrap_text(font, text, limit)
    assert len(lines) > 1 and " ".join(lines) == text
    assert all(width(font, line) <= limit for line in lines)
    short = ui.wrap_and_truncate_text(font, text, limit, 1)
    assert len(short) == 1 and short[0].endswith("...")
    cut = renderer.truncate_text(font, text, limit)
    assert cut.endswith("...") and width(font, cut) <= limit
    assert renderer.truncate_text(font, "one", limit) == "one"
