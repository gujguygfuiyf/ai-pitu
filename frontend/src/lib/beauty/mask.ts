import {
  FACE_OVAL,
  LEFT_BROW,
  LEFT_EYE,
  LIPS_OUTER,
  RIGHT_BROW,
  RIGHT_EYE,
  faceWidth,
  pick,
  scalePolygon,
  type Face,
  type Pt,
} from '../landmarks';
import { context2d, createCanvas } from '../image';

const MASK_MAX_SIDE = 512;

function fillPolygon(ctx: CanvasRenderingContext2D, points: Pt[], scale: number) {
  ctx.beginPath();
  points.forEach((p, i) => (i === 0 ? ctx.moveTo(p.x * scale, p.y * scale) : ctx.lineTo(p.x * scale, p.y * scale)));
  ctx.closePath();
  ctx.fill();
}

/** In-place box blur of one byte channel (run several times ≈ Gaussian). */
export function boxBlur(data: Uint8ClampedArray, width: number, height: number, radius: number, passes = 3) {
  if (radius < 1) return;
  const tmp = new Float32Array(width * height);
  const src = new Float32Array(width * height);
  for (let i = 0; i < src.length; i++) src[i] = data[i * 4];
  const size = radius * 2 + 1;
  for (let pass = 0; pass < passes; pass++) {
    for (let y = 0; y < height; y++) {
      const row = y * width;
      let acc = 0;
      for (let k = -radius; k <= radius; k++) acc += src[row + Math.min(width - 1, Math.max(0, k))];
      for (let x = 0; x < width; x++) {
        tmp[row + x] = acc / size;
        const add = Math.min(width - 1, x + radius + 1);
        const sub = Math.max(0, x - radius);
        acc += src[row + add] - src[row + sub];
      }
    }
    for (let x = 0; x < width; x++) {
      let acc = 0;
      for (let k = -radius; k <= radius; k++) acc += tmp[Math.min(height - 1, Math.max(0, k)) * width + x];
      for (let y = 0; y < height; y++) {
        src[y * width + x] = acc / size;
        const add = Math.min(height - 1, y + radius + 1);
        const sub = Math.max(0, y - radius);
        acc += tmp[add * width + x] - tmp[sub * width + x];
      }
    }
  }
  for (let i = 0; i < src.length; i++) {
    const v = src[i];
    data[i * 4] = v;
    data[i * 4 + 1] = v;
    data[i * 4 + 2] = v;
    data[i * 4 + 3] = 255;
  }
}

/**
 * Low-resolution mask of facial skin: the face outline minus eyes, brows and
 * lips, feathered. White = skin. Sampled with linear filtering on the GPU.
 */
export function buildSkinMask(faces: Face[], width: number, height: number): HTMLCanvasElement {
  const scale = Math.min(1, MASK_MAX_SIDE / Math.max(width, height));
  const canvas = createCanvas(width * scale, height * scale);
  const ctx = context2d(canvas);
  ctx.fillStyle = '#000';
  ctx.fillRect(0, 0, canvas.width, canvas.height);
  if (faces.length === 0) return canvas;

  let widest = 0;
  for (const face of faces) {
    widest = Math.max(widest, faceWidth(face) * scale);
    ctx.fillStyle = '#fff';
    fillPolygon(ctx, scalePolygon(pick(face, FACE_OVAL), 0.95), scale);
    ctx.fillStyle = '#000';
    fillPolygon(ctx, scalePolygon(pick(face, RIGHT_EYE), 1.45), scale);
    fillPolygon(ctx, scalePolygon(pick(face, LEFT_EYE), 1.45), scale);
    fillPolygon(ctx, scalePolygon(pick(face, RIGHT_BROW), 1.25), scale);
    fillPolygon(ctx, scalePolygon(pick(face, LEFT_BROW), 1.25), scale);
    fillPolygon(ctx, scalePolygon(pick(face, LIPS_OUTER), 1.12), scale);
  }

  const image = ctx.getImageData(0, 0, canvas.width, canvas.height);
  boxBlur(image.data, canvas.width, canvas.height, Math.max(1, Math.round(widest * 0.03)));
  ctx.putImageData(image, 0, 0);
  return canvas;
}
