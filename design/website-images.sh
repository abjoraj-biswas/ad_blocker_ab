#!/bin/sh
# website-images.sh: make website/images/ from real screenshots (macOS: needs sips and cwebp).
#
#   design/website-images.sh <shots folder>
#
# The shots folder holds three 2x PNGs:
#
#   app-dashboard.png    the Snip.app window, dark mode, captured on a Retina screen:
#                          python3 design/website-app-demo.py /tmp/snip-demo
#                          HOME=/tmp/snip-demo SNIP_HOSTS=/tmp/snip-demo/hosts \
#                            desktop-mac/dist/Snip.app/Contents/MacOS/Snip &
#                          screencapture -o -x -l <window id> <shots>/app-dashboard.png
#                        (window id: CGWindowListCopyWindowInfo, owner "Snip").
#                        The title bar (56 px) is cut off here; the line under it and the
#                        rounded bottom corners are painted over (website-clean-edges.py,
#                        needs Pillow): the site draws its own window frame.
# Needs cwebp and dwebp (brew install webp).
#   extension-popup.png  \  node design/website-screenshots.mjs <shots folder>
#   extension-stats.png  /
#
# Writes PNG and WebP versions, converted to sRGB so the colours match the page.
set -eu
SHOTS=$1
OUT=$(cd "$(dirname "$0")/.." && pwd)/website/images
SRGB="/System/Library/ColorSync/Profiles/sRGB Profile.icc"
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT
mkdir -p "$OUT"

# name, crop ("x y w h": the window without its title bar), final width, clean edges
make() {
  name=$1; crop=$2; width=$3; clean=${4:-}
  sips --matchTo "$SRGB" --resampleWidth "$width" "$SHOTS/$name.png" --out "$TMP/$name.png" >/dev/null
  if [ -n "$crop" ]; then  # sips ignores --cropOffset, so cwebp crops (losslessly)
    cwebp -quiet -lossless -crop $crop "$TMP/$name.png" -o "$TMP/$name.webp"
    dwebp -quiet "$TMP/$name.webp" -o "$TMP/$name.png"
  fi
  [ -n "$clean" ] && python3 "$(dirname "$0")/website-clean-edges.py" "$TMP/$name.png" >/dev/null
  cp "$TMP/$name.png" "$OUT/$name.png"
  cwebp -quiet -q 88 -m 6 "$OUT/$name.png" -o "$OUT/$name.webp"
  echo "$name: $(sips -g pixelWidth -g pixelHeight "$OUT/$name.png" | awk '/pixel/{printf "%s ", $2}')px," \
       "png $(($(wc -c < "$OUT/$name.png") / 1024)) KB, webp $(($(wc -c < "$OUT/$name.webp") / 1024)) KB"
}
make app-dashboard "0 56 1840 1280" 1840 clean
make extension-popup "" 640
make extension-stats "" 1650
