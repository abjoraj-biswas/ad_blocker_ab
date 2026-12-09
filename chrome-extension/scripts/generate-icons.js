#!/usr/bin/env node
/**
 * generate-icons.js: copy the extension icons from the shared logo folder.
 *
 *   npm run icons
 *
 * The artwork lives in ../logo (see ../logo/brand-sheet.png). This copies:
 *   ../logo/png/extension/icon{16,32,48,128}.png -> icons/
 *   ../logo/logo-mark.svg                        -> icons/logo-mark.svg
 */
import { copyFileSync, existsSync, mkdirSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const EXT = join(dirname(fileURLToPath(import.meta.url)), '..');
const LOGO = join(EXT, '..', 'logo');
const OUT = join(EXT, 'icons');

if (!existsSync(LOGO)) {
  console.error(`Logo folder not found at ${LOGO}`);
  process.exit(1);
}
mkdirSync(OUT, { recursive: true });

for (const size of [16, 32, 48, 128]) {
  copyFileSync(join(LOGO, 'png', 'extension', `icon${size}.png`), join(OUT, `icon${size}.png`));
  console.log(`icons/icon${size}.png`);
}
copyFileSync(join(LOGO, 'logo-mark.svg'), join(OUT, 'logo-mark.svg'));
console.log('icons/logo-mark.svg');
