/**
 * Generate neutral geometric placeholder PNG icons (legacy, adaptive foreground/background)
 * and splash screen PNGs from minimal geometric primitives (replaceable via apps/mobile/assets/).
 */
const fs = require('fs');
const path = require('path');
const zlib = require('zlib');

const MOBILE_ROOT = path.resolve(__dirname, '..');
const ASSETS_DIR = path.join(MOBILE_ROOT, 'assets');
const RES_DIR = path.join(MOBILE_ROOT, 'android', 'app', 'src', 'main', 'res');

function crc32(buf) {
  let c = 0xffffffff;
  for (let i = 0; i < buf.length; i++) {
    c ^= buf[i];
    for (let k = 0; k < 8; k++) {
      c = (c >>> 1) ^ (c & 1 ? 0xedb88320 : 0);
    }
  }
  return (c ^ 0xffffffff) >>> 0;
}

function chunk(type, data) {
  const len = Buffer.alloc(4);
  len.writeUInt32BE(data.length, 0);
  const typeBuf = Buffer.from(type, 'ascii');
  const crc = Buffer.alloc(4);
  crc.writeUInt32BE(crc32(Buffer.concat([typeBuf, data])), 0);
  return Buffer.concat([len, typeBuf, data, crc]);
}

function encodePng(width, height, rgbaFn) {
  const stride = width * 4 + 1;
  const raw = Buffer.alloc(stride * height);
  for (let y = 0; y < height; y++) {
    const rowStart = y * stride;
    raw[rowStart] = 0; // filter type 0
    for (let x = 0; x < width; x++) {
      const [r, g, b, a] = rgbaFn(x, y, width, height);
      const px = rowStart + 1 + x * 4;
      raw[px] = r;
      raw[px + 1] = g;
      raw[px + 2] = b;
      raw[px + 3] = a;
    }
  }
  const ihdr = Buffer.alloc(13);
  ihdr.writeUInt32BE(width, 0);
  ihdr.writeUInt32BE(height, 4);
  ihdr[8] = 8; // bit depth
  ihdr[9] = 6; // RGBA
  const idat = zlib.deflateSync(raw);
  return Buffer.concat([
    Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]),
    chunk('IHDR', ihdr),
    chunk('IDAT', idat),
    chunk('IEND', Buffer.alloc(0))
  ]);
}

function iconForegroundPixel(x, y, w, h) {
  const cx = w / 2;
  const cy = h / 2;
  const dx = Math.abs(x - cx) / (w * 0.34);
  const dy = Math.abs(y - cy) / (h * 0.34);
  const dist = Math.hypot(x - cx, y - cy) / (w * 0.5);
  // Outer rounded frame stroke
  if (dx <= 1.0 && dy <= 1.0 && (dx >= 0.82 || dy >= 0.82)) {
    return [148, 163, 184, 255];
  }
  // Inner circle ring
  if (dist >= 0.17 && dist <= 0.27) {
    return [248, 250, 252, 255];
  }
  return [0, 0, 0, 0];
}

function solidBgPixel() {
  return [15, 23, 42, 255];
}

function compositeIconPixel(x, y, w, h) {
  const fg = iconForegroundPixel(x, y, w, h);
  return fg[3] > 0 ? fg : solidBgPixel();
}

function splashPixel(x, y, w, h) {
  const cx = w / 2;
  const cy = h / 2;
  const minDim = Math.min(w, h);
  const dist = Math.hypot(x - cx, y - cy) / (minDim * 0.5);
  if (dist >= 0.14 && dist <= 0.22) {
    return [248, 250, 252, 255];
  }
  if (Math.abs(x - cx) <= minDim * 0.24 && Math.abs(y - cy) <= minDim * 0.24) {
    const dx = Math.abs(x - cx) / (minDim * 0.24);
    const dy = Math.abs(y - cy) / (minDim * 0.24);
    if (dx >= 0.85 || dy >= 0.85) return [148, 163, 184, 255];
  }
  return solidBgPixel();
}

function writeFileEnsure(filePath, buf) {
  fs.mkdirSync(path.dirname(filePath), { recursive: true });
  fs.writeFileSync(filePath, buf);
}

// 1. Source placeholders in apps/mobile/assets/
fs.mkdirSync(ASSETS_DIR, { recursive: true });
writeFileEnsure(path.join(ASSETS_DIR, 'icon.png'), encodePng(512, 512, compositeIconPixel));
writeFileEnsure(path.join(ASSETS_DIR, 'icon-foreground.png'), encodePng(512, 512, iconForegroundPixel));
writeFileEnsure(path.join(ASSETS_DIR, 'icon-background.png'), encodePng(512, 512, solidBgPixel));
writeFileEnsure(path.join(ASSETS_DIR, 'splash.png'), encodePng(1080, 1920, splashPixel));
console.log('✓ Generated placeholder source icon & splash PNGs in apps/mobile/assets/');

// 2. Sync into Android mipmap & drawable folders if android/ exists
if (fs.existsSync(RES_DIR)) {
  const mipmapSizes = {
    'mipmap-mdpi': 48,
    'mipmap-hdpi': 72,
    'mipmap-xhdpi': 96,
    'mipmap-xxhdpi': 144,
    'mipmap-xxxhdpi': 192
  };
  for (const [folder, size] of Object.entries(mipmapSizes)) {
    const dir = path.join(RES_DIR, folder);
    const fullIcon = encodePng(size, size, compositeIconPixel);
    const fgIcon = encodePng(Math.round(size * 1.5), Math.round(size * 1.5), iconForegroundPixel);
    const bgIcon = encodePng(Math.round(size * 1.5), Math.round(size * 1.5), solidBgPixel);
    writeFileEnsure(path.join(dir, 'ic_launcher.png'), fullIcon);
    writeFileEnsure(path.join(dir, 'ic_launcher_round.png'), fullIcon);
    writeFileEnsure(path.join(dir, 'ic_launcher_foreground.png'), fgIcon);
    writeFileEnsure(path.join(dir, 'ic_launcher_background.png'), bgIcon);
  }
  const splashDirs = [
    'drawable',
    'drawable-port-mdpi',
    'drawable-port-hdpi',
    'drawable-port-xhdpi',
    'drawable-port-xxhdpi',
    'drawable-port-xxxhdpi',
    'drawable-land-mdpi',
    'drawable-land-hdpi',
    'drawable-land-xhdpi',
    'drawable-land-xxhdpi',
    'drawable-land-xxxhdpi'
  ];
  const portSplash = encodePng(720, 1280, splashPixel);
  const landSplash = encodePng(1280, 720, splashPixel);
  for (const dir of splashDirs) {
    const img = dir.includes('-land-') ? landSplash : portSplash;
    writeFileEnsure(path.join(RES_DIR, dir, 'splash.png'), img);
  }
  console.log('✓ Generated Android mipmap & splash PNG resources in android/app/src/main/res/');
}
