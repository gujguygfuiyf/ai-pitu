/** Longest side kept in the editor. Larger photos are scaled down on load. */
export const MAX_SIDE = 2048;

export function createCanvas(width: number, height: number): HTMLCanvasElement {
  const canvas = document.createElement('canvas');
  canvas.width = Math.max(1, Math.round(width));
  canvas.height = Math.max(1, Math.round(height));
  return canvas;
}

export function context2d(canvas: HTMLCanvasElement): CanvasRenderingContext2D {
  const ctx = canvas.getContext('2d', { willReadFrequently: false });
  if (!ctx) throw new Error('浏览器不支持 Canvas 2D');
  return ctx;
}

function fitSize(width: number, height: number, maxSide: number) {
  const scale = Math.min(1, maxSide / Math.max(width, height));
  return { width: Math.round(width * scale), height: Math.round(height * scale) };
}

/** Decode a file or blob into a canvas (EXIF orientation applied, scaled to MAX_SIDE). */
export async function blobToCanvas(blob: Blob, maxSide = MAX_SIDE): Promise<HTMLCanvasElement> {
  let bitmap: ImageBitmap;
  try {
    bitmap = await createImageBitmap(blob, { imageOrientation: 'from-image' });
  } catch {
    throw new Error('读不了这个文件。请用 JPG、PNG 或 WebP（iPhone 的 HEIC 照片先导出成 JPG）。');
  }
  const { width, height } = fitSize(bitmap.width, bitmap.height, maxSide);
  const canvas = createCanvas(width, height);
  const ctx = context2d(canvas);
  ctx.imageSmoothingQuality = 'high';
  ctx.drawImage(bitmap, 0, 0, width, height);
  bitmap.close();
  return canvas;
}

export function cloneCanvas(source: HTMLCanvasElement | OffscreenCanvas | ImageBitmap): HTMLCanvasElement {
  const canvas = createCanvas(source.width, source.height);
  context2d(canvas).drawImage(source, 0, 0);
  return canvas;
}

export function canvasToBlob(canvas: HTMLCanvasElement, type = 'image/png', quality?: number): Promise<Blob> {
  return new Promise((resolve, reject) => {
    canvas.toBlob((blob) => (blob ? resolve(blob) : reject(new Error('导出图片失败'))), type, quality);
  });
}

export function thumbnail(canvas: HTMLCanvasElement, maxSide = 160): string {
  const { width, height } = fitSize(canvas.width, canvas.height, maxSide);
  const small = createCanvas(width, height);
  const ctx = context2d(small);
  ctx.imageSmoothingQuality = 'high';
  ctx.drawImage(canvas, 0, 0, width, height);
  return small.toDataURL('image/jpeg', 0.8);
}

export function downloadBlob(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 2000);
}
