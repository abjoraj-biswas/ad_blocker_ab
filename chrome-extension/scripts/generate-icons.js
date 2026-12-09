#!/usr/bin/env node
/**
 * generate-icons.js: render the MyAdBlocker icon (a red stop-sign octagon
 * with a white bar) to icons/icon{16,32,48,128}.png.
 *
 * Zero dependencies: shapes are drawn with signed-distance functions,
 * antialiased by 4x4 supersampling, and encoded as PNG with node:zlib.
 *
 *   node scripts/generate-icons.js            # writes the 4 extension icons
 *   node scripts/generate-icons.js 512 out.png  # one custom size
 *
 * The desktop app's make_icons.py draws the same design.
 */
import { deflateSync } from 'node:zlib';
import { writeFileSync, mkdirSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import path from 'node:path';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ICON_DIR = path.join(__dirname, '..', 'icons');

// Colours (RGB).
const TOP = [255, 77, 79]; // gradient top
const BOTTOM = [193, 18, 31]; // gradient bottom
const EDGE = [120, 8, 16]; // thin dark outline
const WHITE = [255, 255, 255];

// --- Signed distance functions (negative = inside) -------------------------
// Regular octagon with apothem r, centred at the origin.
function sdOctagon(x, y, r) {
  const ax = Math.abs(x);
  const ay = Math.abs(y);
  return Math.max(ax, ay, (ax + ay) / Math.SQRT2) - r;
}
// Rounded rectangle with half-size (hw, hh) and corner radius rad.
function sdRoundRect(x, y, hw, hh, rad) {
  const qx = Math.abs(x) - hw + rad;
  const qy = Math.abs(y) - hh + rad;
  const outside = Math.hypot(Math.max(qx, 0), Math.max(qy, 0));
  return outside + Math.min(Math.max(qx, qy), 0) - rad;
}

/** Colour (RGBA 0-255) of one sample point in normalised coords (-1..1). */
function shade(nx, ny, size) {
  const R = 0.94; // octagon apothem (fills the canvas with a small margin)
  const dOct = sdOctagon(nx, ny, R);
  if (dOct > 0) return [0, 0, 0, 0];

  // Vertical gradient fill.
  const t = (ny + 1) / 2;
  let c = TOP.map((v, i) => v + (BOTTOM[i] - v) * t);

  // Dark outline near the edge (scaled so it's ~1px at 16px).
  const edgeW = Math.max(0.06, 2 / size);
  if (dOct > -edgeW) c = EDGE;

  // White inner ring (skipped at tiny sizes where it would turn to mush).
  if (size >= 32) {
    const ringOuter = R - 0.12;
    const ringW = 0.055;
    const dRing = sdOctagon(nx, ny, ringOuter);
    if (dRing < 0 && dRing > -ringW) c = WHITE;
  }

  // White horizontal bar (the "stop" glyph).
  const barH = size <= 16 ? 0.19 : 0.15;
  if (sdRoundRect(nx, ny, 0.56, barH, barH * 0.6) < 0) c = WHITE;

  return [c[0], c[1], c[2], 255];
}

/** Render a size x size RGBA buffer with 4x4 supersampling. */
export function renderIcon(size) {
  const SS = 4;
  const buf = Buffer.alloc(size * size * 4);
  for (let py = 0; py < size; py++) {
    for (let px = 0; px < size; px++) {
      let r = 0, g = 0, b = 0, a = 0;
      for (let sy = 0; sy < SS; sy++) {
        for (let sx = 0; sx < SS; sx++) {
          const nx = ((px + (sx + 0.5) / SS) / size) * 2 - 1;
          const ny = ((py + (sy + 0.5) / SS) / size) * 2 - 1;
          const [cr, cg, cb, ca] = shade(nx, ny, size);
          // Premultiply so transparent samples don't darken the edges.
          r += cr * ca; g += cg * ca; b += cb * ca; a += ca;
        }
      }
      const i = (py * size + px) * 4;
      buf[i + 3] = Math.round(a / (SS * SS));
      if (a > 0) {
        buf[i] = Math.round(r / a);
        buf[i + 1] = Math.round(g / a);
        buf[i + 2] = Math.round(b / a);
      }
    }
  }
  return buf;
}

// --- Minimal PNG encoder ----------------------------------------------------
const CRC_TABLE = (() => {
  const t = new Uint32Array(256);
  for (let n = 0; n < 256; n++) {
    let c = n;
    for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
    t[n] = c >>> 0;
  }
  return t;
})();

function crc32(buf) {
  let c = 0xffffffff;
  for (const byte of buf) c = CRC_TABLE[(c ^ byte) & 0xff] ^ (c >>> 8);
  return (c ^ 0xffffffff) >>> 0;
}

function chunk(type, data) {
  const len = Buffer.alloc(4);
  len.writeUInt32BE(data.length);
  const typeAndData = Buffer.concat([Buffer.from(type, 'ascii'), data]);
  const crc = Buffer.alloc(4);
  crc.writeUInt32BE(crc32(typeAndData));
  return Buffer.concat([len, typeAndData, crc]);
}

export function encodePNG(rgba, width, height) {
  const ihdr = Buffer.alloc(13);
  ihdr.writeUInt32BE(width, 0);
  ihdr.writeUInt32BE(height, 4);
  ihdr[8] = 8; // bit depth
  ihdr[9] = 6; // colour type RGBA
  ihdr[10] = 0; // compression
  ihdr[11] = 0; // filter
  ihdr[12] = 0; // no interlace
  // Each scanline is prefixed with filter byte 0 (None).
  const raw = Buffer.alloc((width * 4 + 1) * height);
  for (let y = 0; y < height; y++) {
    raw[y * (width * 4 + 1)] = 0;
    rgba.copy(raw, y * (width * 4 + 1) + 1, y * width * 4, (y + 1) * width * 4);
  }
  return Buffer.concat([
    Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]),
    chunk('IHDR', ihdr),
    chunk('IDAT', deflateSync(raw, { level: 9 })),
    chunk('IEND', Buffer.alloc(0))
  ]);
}

function main() {
  const [sizeArg, outArg] = process.argv.slice(2);
  if (sizeArg) {
    const size = Number(sizeArg);
    const out = outArg || `icon${size}.png`;
    writeFileSync(out, encodePNG(renderIcon(size), size, size));
    console.log(`Wrote ${out}`);
    return;
  }
  mkdirSync(ICON_DIR, { recursive: true });
  for (const size of [16, 32, 48, 128]) {
    const file = path.join(ICON_DIR, `icon${size}.png`);
    writeFileSync(file, encodePNG(renderIcon(size), size, size));
    console.log(`Wrote icons/icon${size}.png`);
  }
}

main();
