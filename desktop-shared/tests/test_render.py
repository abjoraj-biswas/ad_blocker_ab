"""The smooth shapes (render.py), the shape font and the design tokens."""
from pathlib import Path

import pytest
from PIL import Image, ImageFont

import render
import theme as T

FONTS = Path(__file__).resolve().parent.parent / "assets" / "fonts"


def grey_levels(img):
    return len(img.getchannel("A").getcolors())


@pytest.mark.parametrize("name", list(render.ICONS))
def test_icons_are_smooth_and_fill_their_box(name):
    img = render.icon(name, 18, "#16130F")
    assert img.size == (18, 18) and grey_levels(img) > 8
    x0, y0, x1, y1 = img.getchannel("A").getbbox()
    assert x0 >= 1 and y0 >= 1 and x1 <= 17 and y1 <= 17 and x1 - x0 >= 9


def test_mark_has_a_diagonal_gap():
    m = render.mark(64, "#EE4B2B").getchannel("A")
    assert m.getpixel((32, 32)) == 0 and m.getpixel((44, 22)) == 255 and m.getpixel((20, 42)) == 255
    assert m.getpixel((1, 1)) == 0


def test_card_corner_layers():
    cap = render.round_cap(20, "#FFFFFF", "#E4DDD2", 1)
    assert cap.size == (40, 40)
    assert cap.getpixel((0, 0))[3] == 0                       # outside: see-through
    assert cap.getpixel((20, 0))[:3] == (0xE4, 0xDD, 0xD2)    # border
    assert cap.getpixel((20, 20)) == (255, 255, 255, 255)     # fill


def test_toggle_knob_moves():
    on, off = (render.toggle(48, 28, 20, v, "#EE4B2B") for v in (1.0, 0.0))
    assert on.getpixel((34, 14))[:3] == (255, 255, 255) and on.getpixel((10, 14))[:3] == (0xEE, 0x4B, 0x2B)
    assert off.getpixel((14, 14))[:3] == (255, 255, 255)


def test_halo_breathes_and_loops():
    assert render.breathe(0) == pytest.approx(render.breathe(1))
    assert render.breathe(0) == pytest.approx((1, 0.55)) and render.breathe(0.5) == pytest.approx((0.94, 0.25))
    args = (230, 236, 200, 168, "#16130F", "#3A1D15", "#EE4B2B")
    rest, small = render.halos(*args), render.halos(*args, *render.breathe(0.5))
    assert rest.size == (230, 236)
    assert rest.getpixel((0, 0))[3] == 0 and rest.getpixel((115, 4))[3] == 255  # no square around it
    # Near the edge: halo colour at rest, (almost) background when it has shrunk.
    # The disc's soft glow still adds a trace of red there.
    assert rest.getpixel((4, 115))[0] - 0x16 > 10
    assert abs(small.getpixel((4, 115))[0] - 0x16) <= 3


def test_spinner_turns():
    a, b = (render.spinner(230, 93, 3, "#EE4B2B", t) for t in (0, 0.5))
    assert a.tobytes() != b.tobytes() and grey_levels(a) > 50


def test_shape_font_matches_the_pictures():
    """design/build-shapes-font.py must be run again when a shape changes."""
    f = ImageFont.truetype(str(FONTS / render.SHAPES_FILE), 96)
    assert f.getname()[0] == render.SHAPES_FAMILY
    for name, ch in render.GLYPHS.items():
        assert f.getlength(ch) == 96
        mask, (dx, dy) = f.getmask2(ch, mode="L")
        glyph = Image.new("L", (96, 96), 0)
        glyph.paste(Image.frombytes("L", mask.size, bytes(mask)), (dx, dy))
        want = (render.rounded(96, 96, 48, "#000000") if name == "disc" else render.mark(96, "#000000")
                if name == "mark" else render.icon(name, 96, "#000000")).getchannel("A")
        diff = sum(abs(a - b) for a, b in zip(glyph.tobytes(), want.tobytes())) / 255 / (96 * 96)
        assert diff < 0.02, name


def test_desktop_sizes_come_from_the_tokens():
    assert (T.APP["window_width"], T.APP["window_height"]) == (920, 640)
    assert (T.APP["power"], T.APP["power_inner"], T.APP["power_disc"], T.APP["power_mark"]) == (230, 200, 168, 64)
