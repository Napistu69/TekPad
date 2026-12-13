"""Settings saved by one TekPad window must not undo changes made by another window."""
import json

import pytest

from tekpad import config
from tekpad.settings import Settings


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    path = tmp_path / "config.json"
    monkeypatch.setenv("TEKPAD_CONFIG", str(path))
    monkeypatch.setenv("TEKPAD_LEGACY_CONFIG", "")
    return path


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))["settings"]


def test_closing_window_keeps_single_window_turned_back_on_elsewhere(cfg):
    # Two windows started while "Open files in the running window" was off.
    cfg.write_text(json.dumps({"settings": {"single_window": False}}), encoding="utf-8")
    older = Settings.load()
    other = Settings.load()
    assert older.single_window is False

    # The other window turns the option back on.
    other.single_window = True
    other.save()
    assert read(cfg)["single_window"] is True

    # The older window closes and writes its session. It must not write its old "off" back.
    older.session_tabs = ["a.txt"]
    older.save()
    on_disk = read(cfg)
    assert on_disk["single_window"] is True
    assert on_disk["session_tabs"] == ["a.txt"]
    assert older.single_window is True   # the window now agrees with the file


def test_window_still_saves_its_own_changes(cfg):
    cfg.write_text(json.dumps({"settings": {"word_wrap": False, "single_window": True}}), encoding="utf-8")
    win = Settings.load()
    outside = Settings.load()
    outside.single_window = False
    outside.save()
    win.word_wrap = True
    win.save()
    on_disk = read(cfg)
    assert on_disk["word_wrap"] is True
    assert on_disk["single_window"] is False


def test_settings_not_loaded_from_disk_save_everything(cfg):
    s = Settings(word_wrap=True)
    s.save()
    assert read(cfg)["word_wrap"] is True
