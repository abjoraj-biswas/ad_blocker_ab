"""website-clean-edges.py: make a cropped window screenshot a clean rectangle.

    python3 design/website-clean-edges.py <png>      (needs Pillow, as the desktop app does)

The website draws its own window frame around the app screenshot, so the screenshot must be
a clean rectangle of window content. A macOS window captured with screencapture has:
- a dark line under the title bar: black rows at the top are repainted with the first row
  below them;
- rounded, transparent bottom corners: each transparent pixel at the start or end of a row
  gets the colour of that row's first or last solid pixel (the sidebar on the left, the
  page background on the right).
The result has no transparency and keeps its size.
"""
import sys

from PIL import Image

path = sys.argv[1]
im = Image.open(path).convert("RGBA")
w, h = im.size
px = im.load()
top = 0
while top < h and all(px[x, top][:3] == (0, 0, 0) for x in range(0, w, 8)):
    top += 1
for y in range(top):
    for x in range(w):
        px[x, y] = px[x, top]
for y in range(h):
    solid = [x for x in range(w) if px[x, y][3] == 255]
    if not solid:
        sys.exit(f"{path}: row {y} has no solid pixels; crop it off instead")
    first, last = solid[0], solid[-1]
    for x in range(first):
        px[x, y] = px[first, y]
    for x in range(last + 1, w):
        px[x, y] = px[last, y]
im.convert("RGB").save(path)
print(f"{path}: edges cleaned ({w}x{h})")
