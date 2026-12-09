"""The bundled font files match theme.py and what Tk needs (see design/build-fonts.py)."""
from pathlib import Path

import pytest
from PIL import ImageFont

import fonts
import theme

FONTS = Path(__file__).resolve().parent.parent / "assets" / "fonts"
ALL = [(role, weight, name) for role, files in theme.FONT_FILES.items() for weight, name in files.items()]


@pytest.mark.parametrize("role,weight,name", ALL)
def test_family_names_and_tabular_digits(role, weight, name, monkeypatch):
    monkeypatch.setitem(fonts.LOADED, role, True)
    f = ImageFont.truetype(str(FONTS / name), 1000)
    family, style = fonts.face(role, weight)
    assert f.getname() == (family, "Bold" if style == "bold" else "Regular")
    equal_digits = len({round(f.getlength(d)) for d in "0123456789"}) == 1
    assert equal_digits == (role == "display" or weight >= 600)  # counters, not text


def test_only_the_listed_fonts_and_their_licences_are_bundled():
    names = {p.name for p in FONTS.iterdir() if not p.name.startswith(".")}
    licences = {f"{theme.FONT_DISPLAY}-OFL.txt", f"{theme.FONT_BODY}-OFL.txt"}
    assert names == {n for _, _, n in ALL} | licences | {"SnipShapes.ttf"}
