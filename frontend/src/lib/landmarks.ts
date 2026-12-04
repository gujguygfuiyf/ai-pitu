// MediaPipe Face Landmarker indices (checked against FaceLandmarker.FACE_LANDMARKS_* in @mediapipe/tasks-vision).
// "Left/right" in MediaPipe means the subject's side; comments say which side of the photo it lands on.

export type Pt = { x: number; y: number };

/** One detected face, landmark coordinates in image pixels (478 points). */
export type Face = { points: Pt[] };

export const FACE_OVAL = [
  10, 338, 297, 332, 284, 251, 389, 356, 454, 323, 361, 288, 397, 365, 379, 378, 400, 377, 152, 148, 176, 149,
  150, 136, 172, 58, 132, 93, 234, 127, 162, 21, 54, 103, 67, 109,
];

/** Subject's right eye = left side of the photo. Closed ring. */
export const RIGHT_EYE = [33, 246, 161, 160, 159, 158, 157, 173, 133, 155, 154, 153, 145, 144, 163, 7];
export const LEFT_EYE = [263, 466, 388, 387, 386, 385, 384, 398, 362, 382, 381, 380, 374, 373, 390, 249];
export const RIGHT_BROW = [70, 63, 105, 66, 107, 55, 65, 52, 53, 46];
export const LEFT_BROW = [300, 293, 334, 296, 336, 285, 295, 282, 283, 276];
export const LIPS_OUTER = [61, 185, 40, 39, 37, 0, 267, 269, 270, 409, 291, 375, 321, 405, 314, 17, 84, 181, 91, 146];

export const NOSE_TIP = 1;
export const CHIN = 152;
export const FACE_EDGE_PHOTO_LEFT = 234;
export const FACE_EDGE_PHOTO_RIGHT = 454;
export const RIGHT_EYE_CORNERS: [number, number] = [33, 133];
export const LEFT_EYE_CORNERS: [number, number] = [362, 263];

/** Cheek-to-jaw contour points pushed inward for face slimming, with relative weights. */
export const SLIM_PHOTO_LEFT: [number, number][] = [
  [132, 0.7],
  [172, 1.0],
  [150, 0.6],
];
export const SLIM_PHOTO_RIGHT: [number, number][] = [
  [361, 0.7],
  [397, 1.0],
  [379, 0.6],
];

/** Points that move little with expression; used to align a face between two images. */
export const ALIGN_POINTS = [33, 133, 362, 263, 1, 6, 168, 61, 291, 152, 234, 454, 10, 199];

export function dist(a: Pt, b: Pt): number {
  return Math.hypot(a.x - b.x, a.y - b.y);
}

export function lerp(a: Pt, b: Pt, t: number): Pt {
  return { x: a.x + (b.x - a.x) * t, y: a.y + (b.y - a.y) * t };
}

export function centroid(points: Pt[]): Pt {
  let x = 0;
  let y = 0;
  for (const p of points) {
    x += p.x;
    y += p.y;
  }
  return { x: x / points.length, y: y / points.length };
}

export function pick(face: Face, indices: number[]): Pt[] {
  return indices.map((i) => face.points[i]);
}

export function faceWidth(face: Face): number {
  return dist(face.points[FACE_EDGE_PHOTO_LEFT], face.points[FACE_EDGE_PHOTO_RIGHT]);
}

/** Scale a polygon about its centroid (k > 1 grows it). */
export function scalePolygon(points: Pt[], k: number): Pt[] {
  const c = centroid(points);
  return points.map((p) => ({ x: c.x + (p.x - c.x) * k, y: c.y + (p.y - c.y) * k }));
}

export function faceCenter(face: Face): Pt {
  return centroid(pick(face, FACE_OVAL));
}
