"""Suite rule: the default theme is called "Ember", and "Jungle" is a built-in preset."""
from tekpad.gui.theme.palette import DEFAULT_THEME, THEMES, Appearance


def test_default_theme_is_called_ember():
    assert DEFAULT_THEME == "ember"
    assert THEMES["ember"].label == "Ember"
    assert not any(t.label == "TekTribe Ember" for t in THEMES.values())
    assert Appearance().theme == "ember"


def test_older_saved_settings_naming_tektribe_ember_still_load_ember():
    assert Appearance.from_dict({"theme": "tektribe"}).theme == "ember"
    assert Appearance.from_dict({"theme": "TekTribe Ember"}).theme == "ember"


def test_jungle_preset_has_the_suite_colours():
    j = THEMES["jungle"]
    assert j.label == "Jungle"
    assert (j.text, j.accent, j.base_top, j.action) == ("#FFFFFF", "#55FF00", "#00AA00", "#00FF7F")
    assert list(THEMES)[:2] == ["ember", "jungle"]
    a = Appearance(theme="jungle")
    assert Appearance.from_dict({"theme": "jungle"}).theme == "jungle"
    assert a.theme == "jungle"


def test_jungle_accent_text_is_readable_on_glass():
    from tekpad.gui.theme.colour import contrast
    from tekpad.gui.theme.custom import panel_colour
    j = THEMES["jungle"]
    assert contrast(j.accent_fg, panel_colour(j)) >= 3.0
    assert THEMES["ember"].accent_fg == THEMES["ember"].accent
