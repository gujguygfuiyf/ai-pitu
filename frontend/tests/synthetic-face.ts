// A drawn "face" plus hand-placed landmarks, so the WebGL pipeline can be
// tested without the MediaPipe model or a real person's photo.
import {
  FACE_OVAL,
  LEFT_BROW,
  LEFT_EYE,
  LIPS_OUTER,
  RIGHT_BROW,
  RIGHT_EYE,
  type Face,
  type Pt,
} from '../src/lib/landmarks';

export type SyntheticFace = {
  canvas: HTMLCanvasElement;
  face: Face;
  geometry: { cx: number; cy: number; rx: number; ry: number };
};

function seeded(seed: number) {
  let s = seed >>> 0;
  return () => {
    s = (s * 1664525 + 1013904223) >>> 0;
    return s / 2 ** 32;
  };
}

function ellipsePoint(cx: number, cy: number, rx: number, ry: number, deg: number): Pt {
  const t = (deg * Math.PI) / 180;
  return { x: cx + rx * Math.cos(t), y: cy + ry * Math.sin(t) };
}

/** Ring on an ellipse: first half over the top from startDeg, back along the bottom. */
function ring(indices: number[], cx: number, cy: number, rx: number, ry: number, startDeg: number, dir: 1 | -1) {
  const out: [number, Pt][] = [];
  const n = indices.length;
  indices.forEach((index, k) => {
    out.push([index, ellipsePoint(cx, cy, rx, ry, startDeg + dir * (360 * k) / n)]);
  });
  return out;
}

export function makeSyntheticFace(
  width = 640,
  height = 800,
  options: { seed?: number; background?: [string, string] } = {},
): SyntheticFace {
  const canvas = document.createElement('canvas');
  canvas.width = width;
  canvas.height = height;
  const ctx = canvas.getContext('2d')!;
  const rand = seeded(options.seed ?? 7);

  // Background: gradient with a few stripes (edges that must not blur).
  const [bg0, bg1] = options.background ?? ['#5b6f8a', '#2f3d52'];
  const bg = ctx.createLinearGradient(0, 0, width, height);
  bg.addColorStop(0, bg0);
  bg.addColorStop(1, bg1);
  ctx.fillStyle = bg;
  ctx.fillRect(0, 0, width, height);
  ctx.fillStyle = '#8fa3bd';
  for (let x = 20; x < width; x += 60) ctx.fillRect(x, 0, 6, height);

  const cx = width / 2;
  const cy = height * 0.48;
  const rx = width * 0.27;
  const ry = height * 0.3;

  // Skin with "pores": per-pixel noise.
  ctx.fillStyle = 'rgb(214,168,140)';
  ctx.beginPath();
  ctx.ellipse(cx, cy, rx, ry, 0, 0, Math.PI * 2);
  ctx.fill();
  const img = ctx.getImageData(0, 0, width, height);
  for (let y = 0; y < height; y++) {
    for (let x = 0; x < width; x++) {
      const dx = (x - cx) / rx;
      const dy = (y - cy) / ry;
      if (dx * dx + dy * dy < 0.96) {
        const i = (y * width + x) * 4;
        const n = (rand() - 0.5) * 26;
        img.data[i] += n;
        img.data[i + 1] += n * 0.9;
        img.data[i + 2] += n * 0.8;
      }
    }
  }
  ctx.putImageData(img, 0, 0);

  // Dark brown hair over the top of the head (its Cb/Cr fall in the skin range).
  ctx.fillStyle = 'rgb(50,35,30)';
  ctx.beginPath();
  ctx.ellipse(cx, cy - ry * 0.95, rx * 1.2, ry * 0.38, 0, 0, Math.PI * 2);
  ctx.fill();

  // Features.
  const eyeY = cy - ry * 0.12;
  const eyeRx = rx * 0.2;
  const eyeRy = ry * 0.06;
  const eyeL = { x: cx - rx * 0.4, y: eyeY }; // photo left = subject's right eye
  const eyeR = { x: cx + rx * 0.4, y: eyeY };
  ctx.fillStyle = '#2b1d18';
  for (const e of [eyeL, eyeR]) {
    ctx.beginPath();
    ctx.ellipse(e.x, e.y, eyeRx, eyeRy, 0, 0, Math.PI * 2);
    ctx.fill();
  }
  ctx.fillStyle = '#4a3226';
  ctx.fillRect(eyeL.x - eyeRx, eyeY - ry * 0.18, eyeRx * 2, ry * 0.035);
  ctx.fillRect(eyeR.x - eyeRx, eyeY - ry * 0.18, eyeRx * 2, ry * 0.035);
  const mouth = { x: cx, y: cy + ry * 0.48 };
  ctx.fillStyle = '#b0434b';
  ctx.beginPath();
  ctx.ellipse(mouth.x, mouth.y, rx * 0.3, ry * 0.07, 0, 0, Math.PI * 2);
  ctx.fill();

  // Landmarks.
  const points: Pt[] = Array.from({ length: 478 }, () => ({ x: cx, y: cy }));
  FACE_OVAL.forEach((index, k) => {
    points[index] = ellipsePoint(cx, cy, rx, ry, -90 + (360 * k) / FACE_OVAL.length);
  });
  for (const [i, p] of ring(RIGHT_EYE, eyeL.x, eyeL.y, eyeRx, eyeRy, 180, 1)) points[i] = p;
  for (const [i, p] of ring(LEFT_EYE, eyeR.x, eyeR.y, eyeRx, eyeRy, 0, -1)) points[i] = p;
  for (const [i, p] of ring(RIGHT_BROW, eyeL.x, eyeY - ry * 0.165, eyeRx, ry * 0.03, 180, 1)) points[i] = p;
  for (const [i, p] of ring(LEFT_BROW, eyeR.x, eyeY - ry * 0.165, eyeRx, ry * 0.03, 0, -1)) points[i] = p;
  for (const [i, p] of ring(LIPS_OUTER, mouth.x, mouth.y, rx * 0.3, ry * 0.07, 180, 1)) points[i] = p;
  points[1] = { x: cx, y: cy + ry * 0.12 }; // nose tip
  points[6] = { x: cx, y: eyeY };
  points[168] = { x: cx, y: eyeY - ry * 0.05 };
  points[199] = { x: cx, y: cy + ry * 0.75 };

  return { canvas, face: { points }, geometry: { cx, cy, rx, ry } };
}

/**
 * Imitate an edit model's output: scaled and shifted, re-rendered skin texture
 * (different noise), a new background and a colour cast.
 */
export function makeEditedVersion(scale = 1.6, shift: Pt = { x: 12, y: -8 }) {
  const base = makeSyntheticFace(640, 800, { seed: 99, background: ['#c98a4b', '#6d3b2a'] });
  const canvas = document.createElement('canvas');
  canvas.width = Math.round(640 * scale);
  canvas.height = Math.round(800 * scale);
  const ctx = canvas.getContext('2d')!;
  ctx.setTransform(scale, 0, 0, scale, shift.x, shift.y);
  ctx.drawImage(base.canvas, 0, 0);
  ctx.setTransform(1, 0, 0, 1, 0, 0);
  ctx.globalCompositeOperation = 'multiply';
  ctx.fillStyle = 'rgb(225, 225, 255)';
  ctx.fillRect(0, 0, canvas.width, canvas.height);
  ctx.globalCompositeOperation = 'source-over';
  const map = (p: Pt): Pt => ({ x: p.x * scale + shift.x, y: p.y * scale + shift.y });
  return { canvas, face: { points: base.face.points.map(map) }, map };
}
