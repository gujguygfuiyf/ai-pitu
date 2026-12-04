/** Slider values, each 0–100. */
export type BeautyParams = {
  smooth: number;
  whiten: number;
  rosy: number;
  sharpen: number;
  slim: number;
  eyes: number;
};

export type BeautyKey = keyof BeautyParams;

export const ZERO_PARAMS: BeautyParams = { smooth: 0, whiten: 0, rosy: 0, sharpen: 0, slim: 0, eyes: 0 };

export const PRESETS: { id: string; label: string; params: BeautyParams }[] = [
  { id: 'natural', label: '自然', params: { smooth: 45, whiten: 25, rosy: 15, sharpen: 20, slim: 20, eyes: 15 } },
  { id: 'refined', label: '精致', params: { smooth: 70, whiten: 45, rosy: 25, sharpen: 30, slim: 45, eyes: 35 } },
];

export const SLIDERS: { key: BeautyKey; label: string; group: 'skin' | 'shape' }[] = [
  { key: 'smooth', label: '磨皮', group: 'skin' },
  { key: 'whiten', label: '美白', group: 'skin' },
  { key: 'rosy', label: '红润', group: 'skin' },
  { key: 'sharpen', label: '清晰', group: 'skin' },
  { key: 'slim', label: '瘦脸', group: 'shape' },
  { key: 'eyes', label: '大眼', group: 'shape' },
];

export function isZero(p: BeautyParams): boolean {
  return SLIDERS.every(({ key }) => p[key] === 0);
}

export function sameParams(a: BeautyParams, b: BeautyParams): boolean {
  return SLIDERS.every(({ key }) => a[key] === b[key]);
}
