"""Wheel and trackpad events on any widget of a page scroll that page."""
import tkinter as tk
from datetime import datetime

import pytest

import scrolling
import stats_ui


@pytest.mark.parametrize("dx,dy", [(0, 1), (0, -1), (5, -3), (-7, 12), (-1, -1), (0, -32768)])
def test_touchpad_delta_is_unpacked(dx, dy):
    assert scrolling.touchpad_dy((dx << 16) | (dy & 0xFFFF)) == dy


def test_wheel_distances():
    assert scrolling.wheel_pixels(120, mac_lines=False) == 80          # Windows: one notch
    assert 0 < scrolling.wheel_pixels(4, mac_lines=False) < 3           # Windows: precision touchpad
    assert scrolling.wheel_pixels(-1, mac_lines=True) == -16            # macOS mouse


@pytest.mark.parametrize("biggest,ticks", [
    (0, "0 1 2 3 4"), (7, "0 2 4 6 8"), (999, "0 200 400 600 800 1k"), (1000, "0 200 400 600 800 1k"),
    (1900, "0 500 1k 1.5k 2k"), (2050, "0 500 1k 1.5k 2k 2.5k"), (150_000, "0 50k 100k 150k"),
    (7_300_000, "0 2M 4M 6M 8M"),
])
def test_axis_has_round_steps(biggest, ticks):
    assert " ".join(map(stats_ui.compact, stats_ui.axis_ticks(biggest))) == ticks


def test_axis_always_covers_the_data():
    for n in range(20_000):
        t = stats_ui.axis_ticks(n)
        assert n <= t[-1] and 3 <= len(t) <= 6 and len(set(map(stats_ui.compact, t))) == len(t), n


# ------------------------------------------------------------- real widgets

@pytest.fixture
def page(plat):
    import customtkinter as ctk
    import widgets as W
    try:
        root = ctk.CTk()
    except tk.TclError as e:
        pytest.skip(f"no display: {e}")
    root.attributes("-alpha", 0.0)
    root.geometry("500x300")
    W.reset_cache()
    scrolling.install(root)
    p = W.ScrollPage(root, 40, 40)
    p.pack(fill="both", expand=True)
    root.card = W.Card(p)
    root.card.pack(fill="x")
    root.label = ctk.CTkLabel(root.card, text="label")
    root.label.pack(padx=20, pady=20)
    root.hover = []
    root.chart = stats_ui.BarChart(root.card, root.hover.append)
    root.chart.pack(fill="x", padx=20)
    root.chart.set_data("day", [(datetime(2026, 12, d), 900, 99) for d in range(1, 8)])
    p.on_scroll = root.chart.scrolled
    root.text = W.TextCard(root.card, ctk.CTkFont(size=13))
    root.text.pack(fill="x", padx=20, pady=20)
    root.spacer = ctk.CTkFrame(p, height=900)
    root.spacer.pack(fill="x")
    root.page, root.view = p, p._parent_canvas
    root.update()
    yield root
    root.destroy()


def top(root) -> float:
    root.update()
    return root.view.canvasy(0)


def wheel(widget, delta, **kw):
    widget.event_generate("<MouseWheel>", delta=delta, **kw)


def notch(root) -> int:
    return 3 if root.tk.call("tk", "windowingsystem") == "aqua" and tk.TkVersion < 9 else 120


@pytest.mark.parametrize("where", ["label", "chart", "card", "empty space", "margin"])
def test_wheel_over_any_widget_scrolls_the_page(page, where):
    w = {"label": page.label._label, "chart": page.chart._canvas, "card": page.card._canvas,
         "empty space": page.view, "margin": page.page._parent_frame}[where]
    wheel(w, -notch(page))
    down = top(page)
    assert down > 0
    wheel(w, notch(page))
    assert top(page) == 0


def test_small_steps_add_up(page, plat):
    plat.scrolled_pixels = lambda: -0.4
    for _ in range(10):
        wheel(page.chart._canvas, -1)
    assert top(page) == pytest.approx(4, abs=1)


def test_shift_released_in_another_app_does_not_stop_scrolling(page):
    page.event_generate("<KeyPress-Shift_L>")  # and no KeyRelease
    wheel(page.label._label, -notch(page))
    assert top(page) > 0


def test_sideways_scrolling_is_ignored(page):
    wheel(page.label._label, -notch(page), state=1)  # Shift
    assert top(page) == 0


def test_nothing_scrolls_when_everything_fits(page):
    page.spacer.pack_forget()
    page.text.pack_forget()
    page.geometry("500x600")
    page.update()
    wheel(page.label._label, -notch(page))
    assert top(page) == 0


def test_text_box_scrolls_itself_then_the_page(page):
    inner = page.text.box._textbox
    wheel(inner, -notch(page))  # all its text fits: the page moves
    assert top(page) > 0
    page.view.yview_moveto(0)
    page.text.insert("1.0", "\n".join(f"line {i}" for i in range(200)))
    page.update()
    inner.yview_moveto(0)
    wheel(inner, -notch(page))
    assert inner.yview()[0] > 0 and top(page) == 0
    inner.yview_moveto(1)
    wheel(inner, -notch(page))
    assert top(page) > 0


def test_chart_details_hide_while_scrolling(page):
    c = page.chart._canvas
    page.chart._scrolled_at -= 1  # the first layout also counts as scrolling
    c.event_generate("<Motion>", x=200, y=50)
    assert "999 blocked" in page.hover[-1]
    wheel(c, -notch(page))
    page.update()
    c.event_generate("<Motion>", x=200, y=50)
    assert page.hover[-1] == ""
    page.chart._scrolled_at -= 1  # a moment later
    c.event_generate("<Motion>", x=200, y=50)
    assert "999 blocked" in page.hover[-1]


@pytest.mark.skipif(tk.TkVersion < 9, reason="Tk 9 only")
def test_touchpad_event_scrolls(page):
    page.chart._canvas.event_generate("<TouchpadScroll>", delta=-30 & 0xFFFF)
    assert top(page) == pytest.approx(30, abs=1)
