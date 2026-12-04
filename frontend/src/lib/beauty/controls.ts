import {
  CHIN,
  LEFT_EYE,
  LEFT_EYE_CORNERS,
  NOSE_TIP,
  RIGHT_EYE,
  RIGHT_EYE_CORNERS,
  SLIM_PHOTO_LEFT,
  SLIM_PHOTO_RIGHT,
  centroid,
  dist,
  faceWidth,
  lerp,
  pick,
  type Face,
} from '../landmarks';
import type { BeautyParams } from './params';
import { MAX_EYES, MAX_SLIM } from './shaders';

export type WarpControls = {
  slim: Float32Array; // MAX_SLIM x vec4 (x, y, dx, dy)
  slimRadius: Float32Array; // MAX_SLIM
  slimCount: number;
  eyes: Float32Array; // MAX_EYES x vec4 (x, y, radius, strength)
  eyeCount: number;
};

/** Faces large enough to reshape, largest first (at most two). */
function warpFaces(faces: Face[]): Face[] {
  return [...faces].sort((a, b) => faceWidth(b) - faceWidth(a)).slice(0, 2);
}

export function computeWarpControls(faces: Face[], params: BeautyParams): WarpControls {
  const slim = new Float32Array(MAX_SLIM * 4);
  const slimRadius = new Float32Array(MAX_SLIM);
  const eyes = new Float32Array(MAX_EYES * 4);
  let slimCount = 0;
  let eyeCount = 0;
  const slimAmount = params.slim / 100;
  const eyeAmount = params.eyes / 100;

  for (const face of warpFaces(faces)) {
    const w = faceWidth(face);
    if (w < 24) continue;

    if (slimAmount > 0) {
      // Pull the cheek and jaw contour toward a point between nose and chin.
      const target = lerp(face.points[NOSE_TIP], face.points[CHIN], 0.4);
      for (const [index, weight] of [...SLIM_PHOTO_LEFT, ...SLIM_PHOTO_RIGHT]) {
        if (slimCount >= MAX_SLIM) break;
        const p = face.points[index];
        const len = dist(p, target) || 1;
        const magnitude = slimAmount * weight * w * 0.04;
        slim.set([p.x, p.y, ((target.x - p.x) / len) * magnitude, ((target.y - p.y) / len) * magnitude], slimCount * 4);
        slimRadius[slimCount] = w * 0.26;
        slimCount++;
      }
    }

    if (eyeAmount > 0) {
      const eyeSets: [number[], [number, number]][] = [
        [RIGHT_EYE, RIGHT_EYE_CORNERS],
        [LEFT_EYE, LEFT_EYE_CORNERS],
      ];
      for (const [ring, [a, b]] of eyeSets) {
        if (eyeCount >= MAX_EYES) break;
        const center = centroid(pick(face, ring));
        const eyeWidth = dist(face.points[a], face.points[b]);
        eyes.set([center.x, center.y, eyeWidth * 1.05, eyeAmount * 0.25], eyeCount * 4);
        eyeCount++;
      }
    }
  }
  return { slim, slimRadius, slimCount, eyes, eyeCount };
}

/** Bilateral sampling step in pixels, so the blur radius follows face size. */
export function smoothingStep(faces: Face[]): number {
  const widest = faces.reduce((m, f) => Math.max(m, faceWidth(f)), 0);
  return Math.min(6, Math.max(1, widest / 260));
}
