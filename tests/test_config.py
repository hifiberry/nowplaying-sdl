"""Which configuration file is used"""

import os

import pytest

from nowplaying_sdl.config import Config


@pytest.fixture
def files(tmp_path, monkeypatch):
    system, user = tmp_path / "system.conf", tmp_path / "user.conf"
    monkeypatch.setattr(Config, "SYSTEM_CONFIG", str(system))
    monkeypatch.setattr(Config, "USER_CONFIG", str(user))
    monkeypatch.setattr(os, "geteuid", lambda: 1000)
    return system, user


def rotation(value):
    return f"[display]\nrotation = {value}\n"


def test_system_file_is_used_without_a_user_file(files):
    files[0].write_text(rotation(270))
    assert Config().get_int("rotation", "display") == 270


def test_user_file_wins(files):
    files[0].write_text(rotation(270))
    files[1].write_text(rotation(90))
    assert Config().get_int("rotation", "display") == 90


def test_root_uses_the_system_file(files, monkeypatch):
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    files[0].write_text(rotation(270))
    files[1].write_text(rotation(90))
    assert Config().get_int("rotation", "display") == 270


def test_defaults_without_any_file(files):
    assert Config().config_file is None
    assert Config().get_int("rotation", "display") == 0
