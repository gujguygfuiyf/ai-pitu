import { BeautyRenderer } from '../src/lib/beauty/renderer';
import { PRESETS, ZERO_PARAMS, type BeautyParams } from '../src/lib/beauty/params';
import { pasteOriginalFaces } from '../src/lib/facePaste';
import { makeEditedVersion, makeSyntheticFace } from './synthetic-face';

type Check = { name: string; pass: boolean; detail: string };
const checks: Check[] = [];
const images: Record<string, string> = {};

function check(name: string, pass: boolean, detail: string) {
  checks.push({ name, pass, detail });
}

function pixels(source: HTMLCanvasElement): ImageData {
  const c = document.createElement('canvas');
  c.width = source.width;
  c.height = source.height;
  const ctx = c.getContext('2d')!;
  ctx.drawImage(source, 0, 0);
  return ctx.getImageData(0, 0, c.width, c.height);
}

const lum = (d: Uint8ClampedArray, i: number) => 0.299 * d[i] + 0.587 * d[i + 1] + 0.114 * d[i + 2];

function patchStats(img: ImageData, x0: number, y0: number, size: number) {
  const values: number[] = [];
  for (let y = Math.round(y0); y < y0 + size; y++) {
    for (let x = Math.round(x0); x < x0 + size; x++) values.push(lum(img.data, (y * img.width + x) * 4));
  }
  const mean = values.reduce((a, b) => a + b, 0) / values.length;
  const std = Math.sqrt(values.reduce((a, b) => a + (b - mean) ** 2, 0) / values.length);
  return { mean, std };
}

function diff(a: ImageData, b: ImageData) {
  let max = 0;
  let sum = 0;
  for (let i = 0; i < a.data.length; i += 4) {
    for (let c = 0; c < 3; c++) {
      const d = Math.abs(a.data[i + c] - b.data[i + c]);
      max = Math.max(max, d);
      sum += d;
    }
  }
  return { max, mean: sum / ((a.data.length / 4) * 3) };
}

function patchDiff(a: ImageData, b: ImageData, x0: number, y0: number, size: number) {
  let sum = 0;
  let n = 0;
  for (let y = y0; y < y0 + size; y++) {
    for (let x = x0; x < x0 + size; x++) {
      const i = (y * a.width + x) * 4;
      for (let c = 0; c < 3; c++) sum += Math.abs(a.data[i + c] - b.data[i + c]);
      n += 3;
    }
  }
  return sum / n;
}

function isSkin(d: Uint8ClampedArray, i: number) {
  return d[i] > 150 && d[i] - d[i + 2] > 35 && d[i + 1] > 100;
}

function skinSpan(img: ImageData, y: number) {
  let left = -1;
  let right = -1;
  for (let x = 0; x < img.width; x++) {
    if (isSkin(img.data, (y * img.width + x) * 4)) {
      if (left < 0) left = x;
      right = x;
    }
  }
  return { left, right, width: right - left };
}

/** Largest row-to-row jump (px) of a background stripe's centre; seams show up as spikes. */
function stripeMaxJump(img: ImageData, stripeX: number, y0: number, y1: number) {
  let prev: number | null = null;
  let maxJump = 0;
  for (let y = y0; y < y1; y++) {
    let sum = 0;
    let n = 0;
    for (let x = Math.max(0, stripeX - 25); x < Math.min(img.width, stripeX + 25); x++) {
      const i = (y * img.width + x) * 4;
      if (lum(img.data, i) > 135 && !isSkin(img.data, i)) {
        sum += x;
        n++;
      }
    }
    if (n === 0) {
      prev = null;
      continue;
    }
    const centre = sum / n;
    if (prev !== null) maxJump = Math.max(maxJump, Math.abs(centre - prev));
    prev = centre;
  }
  return maxJump;
}

function darkCount(img: ImageData, x0: number, y0: number, w: number, h: number) {
  let n = 0;
  for (let y = y0; y < y0 + h; y++) {
    for (let x = x0; x < x0 + w; x++) if (lum(img.data, (y * img.width + x) * 4) < 70) n++;
  }
  return n;
}

function sideBySide(a: HTMLCanvasElement, b: HTMLCanvasElement): string {
  const c = document.createElement('canvas');
  c.width = a.width * 2 + 8;
  c.height = a.height;
  const ctx = c.getContext('2d')!;
  ctx.fillStyle = '#7a7a79';
  ctx.fillRect(0, 0, c.width, c.height);
  ctx.drawImage(a, 0, 0);
  ctx.drawImage(b, a.width + 8, 0);
  return c.toDataURL('image/png');
}

function snapshot(r: BeautyRenderer): HTMLCanvasElement {
  const c = document.createElement('canvas');
  c.width = r.canvas.width;
  c.height = r.canvas.height;
  c.getContext('2d')!.drawImage(r.canvas, 0, 0);
  return c;
}

function run() {
  const { canvas, face, geometry } = makeSyntheticFace();
  const { cx, cy, rx, ry } = geometry;
  const renderer = new BeautyRenderer();
  check('webgl context + shaders compile', true, `max texture ${renderer.maxTextureSize}`);

  renderer.setImage(canvas);
  renderer.setFaces([face]);
  const source = pixels(canvas);
  const render = (p: BeautyParams) => {
    renderer.render(p);
    return pixels(renderer.canvas);
  };

  // 1. Identity: no flips, no colour shift.
  const ident = diff(source, render(ZERO_PARAMS));
  check('all sliders at 0 leaves the photo unchanged', ident.max <= 2, `max diff ${ident.max}, mean ${ident.mean.toFixed(3)}`);

  // 2. Smoothing reduces skin noise but not the background stripes.
  const cheek = { x: cx - rx * 0.55, y: cy + ry * 0.12, size: 36 };
  const before = patchStats(source, cheek.x, cheek.y, cheek.size);
  const smoothImg = render({ ...ZERO_PARAMS, smooth: 100 });
  const after = patchStats(smoothImg, cheek.x, cheek.y, cheek.size);
  check(
    'smoothing removes skin noise',
    after.std < before.std * 0.5,
    `cheek luminance std ${before.std.toFixed(2)} → ${after.std.toFixed(2)}`,
  );
  const bgChange = patchDiff(source, smoothImg, 4, 4, 70);
  check('smoothing leaves the background alone', bgChange < 0.5, `background mean diff ${bgChange.toFixed(3)}`);
  const eyeBox = { x: Math.round(cx - rx * 0.62), y: Math.round(cy - ry * 0.2), w: Math.round(rx * 0.44), h: Math.round(ry * 0.16) };
  const eyeEdge = patchDiff(source, smoothImg, eyeBox.x, eyeBox.y, Math.min(eyeBox.w, eyeBox.h));
  check('smoothing keeps the eyes sharp', eyeEdge < 3, `eye area mean diff ${eyeEdge.toFixed(3)}`);

  // 3. Whitening brightens skin, without a glow on the background around the face.
  const whiteImg = render({ ...ZERO_PARAMS, whiten: 100 });
  const white = patchStats(whiteImg, cheek.x, cheek.y, cheek.size);
  check('whitening brightens skin', white.mean > before.mean + 8, `cheek luminance ${before.mean.toFixed(1)} → ${white.mean.toFixed(1)}`);
  // Band 6–20 px outside the face outline at cheek height, both sides, avoiding the bright stripes.
  let haloSum = 0;
  let haloN = 0;
  for (let y = Math.round(cy - ry * 0.1); y < cy + ry * 0.3; y++) {
    const half = rx * Math.sqrt(Math.max(0, 1 - ((y - cy) / ry) ** 2));
    for (const sign of [-1, 1]) {
      for (let k = 6; k <= 20; k++) {
        const x = Math.round(cx + sign * (half + k));
        const i = (y * source.width + x) * 4;
        if (lum(source.data, i) > 135) continue; // stripe
        haloSum += lum(whiteImg.data, i) - lum(source.data, i);
        haloN++;
      }
    }
  }
  const halo = haloSum / haloN;
  check('whitening does not glow onto the background', halo < 2.5, `background just outside the face brightened by ${halo.toFixed(2)} levels`);
  const hair0 = patchStats(source, cx - 15, cy - ry * 0.9, 30);
  const hair1 = patchStats(whiteImg, cx - 15, cy - ry * 0.9, 30);
  check('whitening keeps dark hair dark', hair1.mean - hair0.mean < 3, `hair luminance ${hair0.mean.toFixed(1)} → ${hair1.mean.toFixed(1)}`);

  // 4. Slimming narrows the jaw, symmetrically, and keeps the forehead width.
  const jawY = Math.round(cy + ry * 0.55);
  const jaw0 = skinSpan(source, jawY);
  const slimImg = render({ ...ZERO_PARAMS, slim: 100 });
  const jaw1 = skinSpan(slimImg, jawY);
  const shrink = (jaw0.width - jaw1.width) / jaw0.width;
  check('face slimming narrows the jaw', shrink > 0.04 && shrink < 0.25, `jaw width ${jaw0.width}px → ${jaw1.width}px (${(shrink * 100).toFixed(1)}%)`);
  const asym = Math.abs((jaw1.left - jaw0.left) - (jaw0.right - jaw1.right));
  check('face slimming is symmetric', asym <= 3, `left moved ${jaw1.left - jaw0.left}px, right moved ${jaw0.right - jaw1.right}px`);
  // Stripes at x = 23 + 60k. Use the nearest ones whose ±25px window stays clear
  // of the face outline (still inside the slimming radius of ~88px).
  const nearLeft = 23 + 60 * Math.floor((cx - rx - 30 - 23) / 60);
  const nearRight = 23 + 60 * Math.ceil((cx + rx + 30 - 23) / 60);
  const seam = Math.max(
    stripeMaxJump(slimImg, nearLeft, Math.round(cy - ry * 0.3), Math.round(cy + ry)),
    stripeMaxJump(slimImg, nearRight, Math.round(cy - ry * 0.3), Math.round(cy + ry)),
  );
  check('face slimming bends the background smoothly (no seams)', seam <= 1.5, `largest row-to-row jump ${seam.toFixed(2)}px`);
  const browY = Math.round(cy - ry * 0.45);
  const top0 = skinSpan(source, browY);
  const top1 = skinSpan(slimImg, browY);
  check('face slimming leaves the forehead', Math.abs(top0.width - top1.width) <= 4, `forehead width ${top0.width}px → ${top1.width}px`);

  // 5. Big eyes enlarge the dark eye area.
  const eyes0 = darkCount(source, eyeBox.x, eyeBox.y, eyeBox.w, eyeBox.h);
  const eyesImg = render({ ...ZERO_PARAMS, eyes: 100 });
  const eyes1 = darkCount(eyesImg, eyeBox.x, eyeBox.y, eyeBox.w, eyeBox.h);
  check('big eyes enlarge the eyes', eyes1 > eyes0 * 1.15, `dark pixels ${eyes0} → ${eyes1}`);

  // 6. No face: smoothing/shape must not touch the photo.
  renderer.setFaces([]);
  const noFace = diff(source, render({ ...ZERO_PARAMS, smooth: 100, slim: 100, eyes: 100 }));
  check('without a face, smoothing and reshaping do nothing', noFace.max <= 2, `max diff ${noFace.max}`);
  renderer.setFaces([face]);

  // Images for a visual check.
  for (const preset of PRESETS) {
    renderer.render(preset.params);
    images[`preset-${preset.id}`] = sideBySide(canvas, snapshot(renderer));
  }
  renderer.render({ ...ZERO_PARAMS, slim: 100, eyes: 100 });
  images['shape-max'] = sideBySide(canvas, snapshot(renderer));
  renderer.render({ ...ZERO_PARAMS, smooth: 100 });
  const zoom = document.createElement('canvas');
  zoom.width = 240;
  zoom.height = 240;
  const zctx = zoom.getContext('2d')!;
  zctx.imageSmoothingEnabled = false;
  zctx.drawImage(canvas, cheek.x - 40, cheek.y - 40, 120, 120, 0, 0, 240, 240);
  const zoom2 = document.createElement('canvas');
  zoom2.width = 240;
  zoom2.height = 240;
  const z2 = zoom2.getContext('2d')!;
  z2.imageSmoothingEnabled = false;
  z2.drawImage(snapshot(renderer), cheek.x - 40, cheek.y - 40, 120, 120, 0, 0, 240, 240);
  images['smooth-zoom'] = sideBySide(zoom, zoom2);
}

function correlation(a: number[], b: number[]) {
  const n = a.length;
  const ma = a.reduce((s, v) => s + v, 0) / n;
  const mb = b.reduce((s, v) => s + v, 0) / n;
  let sab = 0;
  let saa = 0;
  let sbb = 0;
  for (let i = 0; i < n; i++) {
    sab += (a[i] - ma) * (b[i] - mb);
    saa += (a[i] - ma) ** 2;
    sbb += (b[i] - mb) ** 2;
  }
  return sab / Math.sqrt(saa * sbb);
}

function runPasteTests() {
  const original = makeSyntheticFace();
  const edited = makeEditedVersion();
  const { canvas: out, report } = pasteOriginalFaces(original.canvas, [original.face], edited.canvas, [edited.face]);
  check('lock features pastes the face', report.pasted === 1, `pasted ${report.pasted}, skipped ${report.skipped}`);

  const o = pixels(original.canvas);
  const e = pixels(edited.canvas);
  const r = pixels(out);
  const { cx, cy, rx, ry } = original.geometry;

  // Skin texture inside the face should now come from the original photo.
  const fromOrig: number[] = [];
  const fromEdited: number[] = [];
  const result: number[] = [];
  for (let y = cy + ry * 0.05; y < cy + ry * 0.3; y += 3) {
    for (let x = cx - rx * 0.55; x < cx - rx * 0.3; x += 3) {
      const q = edited.map({ x, y });
      const qi = (Math.round(q.y) * r.width + Math.round(q.x)) * 4;
      fromOrig.push(lum(o.data, (Math.round(y) * o.width + Math.round(x)) * 4));
      fromEdited.push(lum(e.data, qi));
      result.push(lum(r.data, qi));
    }
  }
  const cOrig = correlation(result, fromOrig);
  const cEdit = correlation(result, fromEdited);
  check(
    'pasted skin texture comes from the original',
    cOrig > 0.6 && cOrig > cEdit + 0.3,
    `correlation with original ${cOrig.toFixed(2)}, with edited ${cEdit.toFixed(2)}`,
  );

  // Background stays exactly as the model produced it.
  const bg = patchDiff(e, r, 4, 4, 90);
  check('lock features leaves the new background alone', bg < 0.5, `background mean diff ${bg.toFixed(3)}`);

  // Colour follows the edited image's lighting (the blue cast).
  const blueShift = (img: ImageData, pts: { x: number; y: number }) => {
    const i = (Math.round(pts.y) * img.width + Math.round(pts.x)) * 4;
    return img.data[i + 2] - img.data[i];
  };
  const probe = edited.map({ x: cx - rx * 0.1, y: cy + ry * 0.25 });
  const probeOrig = { x: cx - rx * 0.1, y: cy + ry * 0.25 };
  check(
    'pasted face is colour-matched to the edit',
    blueShift(r, probe) > blueShift(o, probeOrig) + 4,
    `blue−red at cheek: original ${blueShift(o, probeOrig)}, result ${blueShift(r, probe)}, edited ${blueShift(e, probe)}`,
  );

  // A face whose shape changed a lot is skipped instead of pasted badly.
  const warped = { points: edited.face.points.map((p, i) => (i === 152 || i === 61 || i === 291 ? { x: p.x, y: p.y + 120 } : p)) };
  const skipped = pasteOriginalFaces(original.canvas, [original.face], edited.canvas, [warped]).report;
  check('lock features skips a face that changed shape', skipped.pasted === 0, `pasted ${skipped.pasted}, skipped ${skipped.skipped}`);

  images['lock-features'] = (() => {
    const c = document.createElement('canvas');
    const w = 320;
    const h = 400;
    c.width = w * 3 + 16;
    c.height = h;
    const ctx = c.getContext('2d')!;
    ctx.fillStyle = '#7a7a79';
    ctx.fillRect(0, 0, c.width, c.height);
    ctx.drawImage(original.canvas, 0, 0, w, h);
    ctx.drawImage(edited.canvas, w + 8, 0, w, h);
    ctx.drawImage(out, 2 * (w + 8), 0, w, h);
    return c.toDataURL('image/png');
  })();
}

try {
  run();
} catch (err) {
  check('renderer runs without throwing', false, String(err instanceof Error ? err.stack : err));
}
try {
  runPasteTests();
} catch (err) {
  check('face paste runs without throwing', false, String(err instanceof Error ? err.stack : err));
}

const ok = checks.every((c) => c.pass);
(window as unknown as { __renderResults: unknown }).__renderResults = { ok, checks, images };
document.getElementById('log')!.textContent = checks.map((c) => `${c.pass ? 'PASS' : 'FAIL'} ${c.name} — ${c.detail}`).join('\n');
