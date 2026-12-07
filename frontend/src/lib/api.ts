export type EngineOption = {
  id: string;
  name?: string;
  label: string;
  model: string;
  models?: string[];
  ready: boolean;
  detail: string;
  remote: boolean;
  supports_seed: boolean;
  /** How many other versions can go along as reference images (0 = none). */
  max_refs?: number;
};

/** Other versions sent along with the photo being edited, named by filmstrip number. */
export type EditRefs = { baseLabel: string; refs: { blob: Blob; label: string }[] };

export type Health = {
  ok: boolean;
  engine: string;
  default_engine?: string;
  ready: boolean;
  detail: string;
  pending: number;
  /** Name to show, e.g. "阿里云百炼". */
  label?: string;
  /** True when the backend forwards photos to a third-party service. */
  remote?: boolean;
  /** False when the same seed does not reproduce a result. */
  supports_seed?: boolean;
  /** All engines configured on this backend that the user can choose between. */
  engines?: EngineOption[];
};

export type JobInfo = {
  job_id: string;
  engine?: string;
  model?: string | null;
  status: 'queued' | 'running' | 'done' | 'error';
  progress: number;
  message: string;
  position: number;
  /** null when the engine cannot reproduce a result from a seed. */
  seed: number | null;
  elapsed: number;
  error?: string;
  result_url?: string;
  width?: number;
  height?: number;
};

const STORAGE_KEY = 'aipitu.apiBase';

/** Empty string = same origin (the Vite dev server proxies /api to the backend). */
export function getApiBase(): string {
  try {
    const saved = localStorage.getItem(STORAGE_KEY);
    if (saved !== null) return saved;
  } catch {
    // storage unavailable (private mode); use the default
  }
  return (import.meta.env.VITE_API_BASE as string | undefined) ?? '';
}

export function setApiBase(value: string): void {
  const clean = value.trim().replace(/\/+$/, '');
  try {
    if (clean) localStorage.setItem(STORAGE_KEY, clean);
    else localStorage.removeItem(STORAGE_KEY);
  } catch {
    // ignore
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let resp: Response;
  try {
    resp = await fetch(`${getApiBase()}${path}`, init);
  } catch {
    throw new Error('连不上后端。确认后端已经启动，地址填写正确。');
  }
  if (!resp.ok) {
    let detail = `HTTP ${resp.status}`;
    try {
      const body = await resp.json();
      if (typeof body?.detail === 'string') detail = body.detail;
    } catch {
      // not JSON
    }
    throw new Error(detail);
  }
  return resp.json() as Promise<T>;
}

export function getHealth(): Promise<Health> {
  return request<Health>('/api/health');
}

export function submitEdit(
  image: Blob,
  prompt: string,
  seed?: number,
  engine?: string,
  model?: string,
  hasFace = false,
  extra?: EditRefs,
): Promise<JobInfo> {
  const form = new FormData();
  form.append('image', image, 'photo.jpg');
  form.append('prompt', prompt);
  if (seed !== undefined && Number.isFinite(seed)) form.append('seed', String(seed));
  if (engine) form.append('engine', engine);
  if (model) form.append('model', model);
  if (hasFace) form.append('has_face', 'true');
  if (extra) {
    form.append('base_label', extra.baseLabel);
    extra.refs.forEach((r, i) => form.append('refs', r.blob, `ref-${i + 1}.jpg`));
    form.append('ref_labels', extra.refs.map((r) => r.label).join(','));
  }
  return request<JobInfo>('/api/edit', { method: 'POST', body: form });
}

/** An edit instruction offered as a chip; `lock` turns on 锁定五官 when picked. */
export type Suggestion = { text: string; lock: boolean };

export type SuggestResult = {
  suggestions: Suggestion[];
  source: 'gemini' | 'fallback';
  reason?: string;
};

/** Instructions written for this photo by the backend's small Gemini model (or the fixed list). */
export function getSuggestions(image: Blob, signal?: AbortSignal): Promise<SuggestResult> {
  const form = new FormData();
  form.append('image', image, 'photo.jpg');
  return request<SuggestResult>('/api/suggest', { method: 'POST', body: form, signal });
}

export function getJob(id: string): Promise<JobInfo> {
  return request<JobInfo>(`/api/jobs/${id}`);
}

export async function fetchResult(job: JobInfo): Promise<Blob> {
  const resp = await fetch(`${getApiBase()}${job.result_url}`);
  if (!resp.ok) throw new Error(`下载结果失败（HTTP ${resp.status}）`);
  return resp.blob();
}

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

/** Submit an edit and poll until it finishes. Throws on failure or abort. */
export async function runEdit(
  image: Blob,
  prompt: string,
  seed: number | undefined,
  onUpdate: (job: JobInfo) => void,
  signal: AbortSignal,
  engine?: string,
  model?: string,
  hasFace = false,
  extra?: EditRefs,
): Promise<{ job: JobInfo; blob: Blob }> {
  let job = await submitEdit(image, prompt, seed, engine, model, hasFace, extra);
  onUpdate(job);
  let failures = 0;
  while (job.status === 'queued' || job.status === 'running') {
    await sleep(job.status === 'queued' ? 1000 : 600);
    if (signal.aborted) throw new DOMException('已停止等待', 'AbortError');
    try {
      job = await getJob(job.job_id);
      failures = 0;
      onUpdate(job);
    } catch (err) {
      if (++failures >= 5) throw err;
    }
  }
  if (job.status === 'error') throw new Error(job.error || '改图失败');
  return { job, blob: await fetchResult(job) };
}
