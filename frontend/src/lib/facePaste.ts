// "Lock facial features": after a background or outfit edit, put the
// original face back onto the edited image so the person still looks like
// themselves. Align with a similarity transform, colour-match to the new
// lighting, and blend with a feathered mask.
import { boxBlur } from './beauty/mask';
import { context2d, createCanvas } from './image';
import { ALIGN_POINTS, FACE_OVAL, faceCenter, faceWidth, pick, scalePolygon, type Face, type Pt } from './landmarks';

export type Similarity = { a: number; b: number; c: number; d: number; e: number; f: number };

/** Least-squares rotation + uniform scale + translation mapping src onto dst. */
export function similarity(src: Pt[], dst: Pt[]): Similarity {
  const n = src.length;
  const ms = { x: 0, y: 0 };
  const md = { x: 0, y: 0 };
  for (let i = 0; i < n; i++) {
    ms.x += src[i].x / n;
    ms.y += src[i].y / n;
    md.x += dst[i].x / n;
    md.y += dst[i].y / n;
  }
  let sxx = 0;
  let dot = 0;
  let cross = 0;
  for (let i = 0; i < n; i++) {
    const px = src[i].x - ms.x;
    const py = src[i].y - ms.y;
    const qx = dst[i].x - md.x;
    const qy = dst[i].y - md.y;
    sxx += px * px + py * py;
    dot += px * qx + py * qy;
    cross += px * qy - py * qx;
  }
  const sc = dot / sxx; // s·cosθ
  const ss = cross / sxx; // s·sinθ
  // x' = sc·x − ss·y + e ;  y' = ss·x + sc·y + f   (canvas setTransform order a,b,c,d,e,f)
  return { a: sc, b: ss, c: -ss, d: sc, e: md.x - (sc * ms.x - ss * ms.y), f: md.y - (ss * ms.x + sc * ms.y) };
}

export function apply(t: Similarity, p: Pt): Pt {
  return { x: t.a * p.x + t.c * p.y + t.e, y: t.b * p.x + t.d * p.y + t.f };
}

function pairFaces(original: Face[], result: Face[], origSize: Pt, resultSize: Pt): [Face, Face][] {
  const norm = (f: Face, size: Pt) => {
    const c = faceCenter(f);
    return { x: c.x / size.x, y: c.y / size.y };
  };
  const used = new Set<number>();
  const pairs: [Face, Face][] = [];
  for (const o of original) {
    const oc = norm(o, origSize);
    let best = -1;
    let bestDist = 0.15; // faces must roughly stay in place
    result.forEach((r, i) => {
      if (used.has(i)) return;
      const rc = norm(r, resultSize);
      const d = Math.hypot(oc.x - rc.x, oc.y - rc.y);
      if (d < bestDist) {
        best = i;
        bestDist = d;
      }
    });
    if (best >= 0) {
      used.add(best);
      pairs.push([o, result[best]]);
    }
  }
  return pairs;
}

function featheredMask(face: Face, width: number, height: number): HTMLCanvasElement {
  // Inner part of the face outline (stays clear of hairline and jaw edge).
  const scale = Math.min(1, 384 / Math.max(width, height));
  const small = createCanvas(width * scale, height * scale);
  const ctx = context2d(small);
  ctx.fillStyle = '#000';
  ctx.fillRect(0, 0, small.width, small.height);
  ctx.fillStyle = '#fff';
  ctx.beginPath();
  scalePolygon(pick(face, FACE_OVAL), 0.86).forEach((p, i) =>
    i === 0 ? ctx.moveTo(p.x * scale, p.y * scale) : ctx.lineTo(p.x * scale, p.y * scale),
  );
  ctx.closePath();
  ctx.fill();
  const img = ctx.getImageData(0, 0, small.width, small.height);
  boxBlur(img.data, small.width, small.height, Math.max(1, Math.round(faceWidth(face) * scale * 0.05)));
  // Move the mask into the alpha channel so it can be used with destination-in.
  for (let i = 0; i < img.data.length; i += 4) {
    img.data[i + 3] = img.data[i];
    img.data[i] = img.data[i + 1] = img.data[i + 2] = 255;
  }
  ctx.putImageData(img, 0, 0);
  const full = createCanvas(width, height);
  const fctx = context2d(full);
  fctx.imageSmoothingQuality = 'high';
  fctx.drawImage(small, 0, 0, width, height);
  return full;
}

/** Shift the pasted face's colour statistics toward the edited image's face. */
function matchColour(patch: ImageData, target: ImageData, strength = 0.75) {
  const stats = (img: ImageData, weights: Uint8ClampedArray) => {
    const mean = [0, 0, 0];
    const sq = [0, 0, 0];
    let w = 0;
    for (let i = 0; i < img.data.length; i += 4) {
      if (weights[i + 3] < 200) continue;
      w++;
      for (let c = 0; c < 3; c++) {
        mean[c] += img.data[i + c];
        sq[c] += img.data[i + c] ** 2;
      }
    }
    if (w === 0) return null;
    return mean.map((m, c) => {
      const mu = m / w;
      return { mu, sd: Math.sqrt(Math.max(1, sq[c] / w - mu * mu)) };
    });
  };
  const src = stats(patch, patch.data);
  const dst = stats(target, patch.data);
  if (!src || !dst) return;
  for (let i = 0; i < patch.data.length; i += 4) {
    if (patch.data[i + 3] === 0) continue;
    for (let c = 0; c < 3; c++) {
      const ratio = Math.min(1.25, Math.max(0.8, dst[c].sd / src[c].sd));
      const matched = (patch.data[i + c] - src[c].mu) * ratio + dst[c].mu;
      patch.data[i + c] = patch.data[i + c] + (matched - patch.data[i + c]) * strength;
    }
  }
}

export type PasteReport = { pasted: number; skipped: number };

/**
 * Paste faces from `original` onto `edited` (returns a new canvas). Faces that
 * moved or changed shape too much are skipped rather than pasted badly.
 */
export function pasteOriginalFaces(
  original: HTMLCanvasElement,
  originalFaces: Face[],
  edited: HTMLCanvasElement,
  editedFaces: Face[],
): { canvas: HTMLCanvasElement; report: PasteReport } {
  const out = createCanvas(edited.width, edited.height);
  const octx = context2d(out);
  octx.drawImage(edited, 0, 0);
  const pairs = pairFaces(
    originalFaces,
    editedFaces,
    { x: original.width, y: original.height },
    { x: edited.width, y: edited.height },
  );
  let pasted = 0;
  for (const [src, dst] of pairs) {
    const srcPts = pick(src, ALIGN_POINTS);
    const dstPts = pick(dst, ALIGN_POINTS);
    const t = similarity(srcPts, dstPts);
    // Residual after alignment, relative to face width: large = pose/expression changed.
    const residual =
      Math.sqrt(srcPts.reduce((acc, p, i) => {
        const q = apply(t, p);
        return acc + (q.x - dstPts[i].x) ** 2 + (q.y - dstPts[i].y) ** 2;
      }, 0) / srcPts.length) / faceWidth(dst);
    if (residual > 0.05) continue;

    const layer = createCanvas(edited.width, edited.height);
    const lctx = context2d(layer);
    lctx.setTransform(t.a, t.b, t.c, t.d, t.e, t.f);
    lctx.imageSmoothingQuality = 'high';
    lctx.drawImage(original, 0, 0);
    lctx.setTransform(1, 0, 0, 1, 0, 0);
    lctx.globalCompositeOperation = 'destination-in';
    lctx.drawImage(featheredMask(dst, edited.width, edited.height), 0, 0);
    lctx.globalCompositeOperation = 'source-over';

    const patch = lctx.getImageData(0, 0, layer.width, layer.height);
    matchColour(patch, octx.getImageData(0, 0, out.width, out.height));
    lctx.putImageData(patch, 0, 0);
    octx.drawImage(layer, 0, 0);
    pasted++;
  }
  return { canvas: out, report: { pasted, skipped: originalFaces.length - pasted } };
}
