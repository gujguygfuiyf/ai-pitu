import { useCallback, useEffect, useMemo, useRef, useState, type DragEvent } from 'react';
import { BeautyPanel, type FaceStatus } from './components/BeautyPanel';
import { CheckerMark } from './components/Checker';
import { DarkroomReceipt, type ReceiptEntry } from './components/DarkroomReceipt';
import { DropZone, type SamplePortrait } from './components/DropZone';
import { BasePicker } from './components/BasePicker';
import { BillingModal } from './components/BillingModal';
import { EditPanel, formatJobStatus, type EditRequest, type JobState } from './components/EditPanel';
import { HistoryStrip } from './components/HistoryStrip';
import {
  IconAlert,
  IconCheck,
  IconChevronDown,
  IconDownload,
  IconImage,
  IconReceipt,
  IconRedo,
  IconSparkles,
  IconUndo,
  IconWallet,
  IconWand,
} from './components/Icons';
import { Stage, type StageBackdrop } from './components/Stage';
import {
  ApiError,
  getBillingMe,
  getHealth,
  getSuggestions,
  runEdit,
  type BillingState,
  type EngineOption,
  type Health,
  type SuggestResult,
} from './lib/api';
import { SLIDERS, ZERO_PARAMS, isZero, type BeautyParams } from './lib/beauty/params';
import { BeautyRenderer } from './lib/beauty/renderer';
import { detectFaces } from './lib/faceDetector';
import { pasteOriginalFaces } from './lib/facePaste';
import { blobToCanvas, canvasToBlob, cloneCanvas, createCanvas, downloadBlob, thumbnail } from './lib/image';
import type { Face } from './lib/landmarks';

/** One saved state of the photo. `faces`: undefined = not detected yet, null = detection failed. */
type Version = {
  id: string;
  label: string;
  note?: string;
  receiptMeta?: string;
  canvas: HTMLCanvasElement;
  thumb: string;
  parentId: string | null;
  faces?: Face[] | null;
};

type Tab = 'beauty' | 'edit';
type ToastState = { text: string; kind: 'ok' | 'error' };

const ENGINE_NAMES: Record<string, string> = {
  mock: '模拟模式',
  comfyui: '本机 ComfyUI',
  diffusers: 'diffusers',
  dashscope: '阿里云百炼',
  fal: 'fal.ai',
  gemini: 'Google Gemini',
  minimax: 'MiniMax',
};

const ENGINE_STORAGE_KEY = 'aipitu.engine';

function getInitialEngine(): string {
  try {
    return localStorage.getItem(ENGINE_STORAGE_KEY) ?? '';
  } catch {
    return '';
  }
}

let counter = 0;
function makeVersion(
  canvas: HTMLCanvasElement,
  label: string,
  parentId: string | null,
  note?: string,
  receiptMeta?: string,
): Version {
  counter += 1;
  return { id: `v${counter}`, label, note, receiptMeta, canvas, thumb: thumbnail(canvas), parentId };
}

function summarizeBeauty(p: BeautyParams): string {
  return SLIDERS.filter(({ key }) => p[key] > 0)
    .map(({ key, label }) => `${label} ${p[key]}`)
    .join(' · ');
}

function makeTicketNo(): string {
  return String(Math.floor(1000 + Math.random() * 9000));
}

/** A copy no longer than `maxSide` on either side (the canvas itself when already small enough). */
function shrink(canvas: HTMLCanvasElement, maxSide: number): HTMLCanvasElement {
  const scale = Math.min(1, maxSide / Math.max(canvas.width, canvas.height));
  if (scale === 1) return canvas;
  const out = createCanvas(Math.round(canvas.width * scale), Math.round(canvas.height * scale));
  out.getContext('2d')?.drawImage(canvas, 0, 0, out.width, out.height);
  return out;
}

const message = (err: unknown) => (err instanceof Error ? err.message : String(err));

export default function App() {
  const [selectedEngineId, setSelectedEngineId] = useState<string>(getInitialEngine);
  const [modelByEngine, setModelByEngine] = useState<Record<string, string>>({});
  const [backdrop, setBackdrop] = useState<StageBackdrop>('paper');
  const [compareTarget, setCompareTarget] = useState<'parent' | 'original'>('parent');
  const [versions, setVersions] = useState<Version[]>([]);
  const [currentId, setCurrentId] = useState<string | null>(null);
  const [ticketNo, setTicketNo] = useState<string>(makeTicketNo);
  const [tab, setTab] = useState<Tab>('beauty');
  const [params, setParams] = useState<BeautyParams>(ZERO_PARAMS);
  const [faceError, setFaceError] = useState('');
  const [rendererError, setRendererError] = useState<string | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [loadingSampleId, setLoadingSampleId] = useState<string | null>(null);
  const [workspaceDragOver, setWorkspaceDragOver] = useState(false);
  const [exportMenuOpen, setExportMenuOpen] = useState(false);
  const [receiptOpen, setReceiptOpen] = useState(false);
  const [billing, setBilling] = useState<BillingState | null>(null);
  const [billingOpen, setBillingOpen] = useState(false);
  const [billingReason, setBillingReason] = useState<string | null>(null);
  const [watchOrderNo, setWatchOrderNo] = useState<string | null>(null);
  const [health, setHealth] = useState<Health | null>(null);
  const [healthError, setHealthError] = useState<string | null>(null);
  const [job, setJob] = useState<JobState>({ kind: 'idle' });
  const [stageTick, setStageTick] = useState(() => Date.now());
  const [toast, setToast] = useState<ToastState | null>(null);
  // An edit waiting for the user to pick which version it starts from.
  const [pendingEdit, setPendingEdit] = useState<EditRequest | null>(null);
  const versionNo = (id: string) => String(versions.findIndex((v) => v.id === id) + 1).padStart(2, '0');

  const rendererRef = useRef<BeautyRenderer | null>(null);
  const abortRef = useRef<AbortController | null>(null);
  const detecting = useRef(new Set<string>());
  const fileInput = useRef<HTMLInputElement>(null);
  const exportWrapRef = useRef<HTMLDivElement>(null);

  const currentIndex = versions.findIndex((v) => v.id === currentId);
  const current = currentIndex >= 0 ? versions[currentIndex] : null;
  const original = versions.length > 0 ? versions[0] : null;
  const parent = current?.parentId ? (versions.find((v) => v.id === current.parentId) ?? null) : null;
  const canUndo = currentIndex > 0;
  const canRedo = currentIndex >= 0 && currentIndex < versions.length - 1;

  // Lock pure warm-paper aesthetic attribute on <html>
  useEffect(() => {
    document.documentElement.dataset.genre = 'warm-paper';
  }, []);

  // Detect Alipay return_url redirect and trigger server-side polling (never trusts URL params to grant credits).
  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const returnedOrder = params.get('out_trade_no')?.trim() || '';
    const isPayReturn = params.get('pay_return') === '1' || returnedOrder.startsWith('AP');
    if (isPayReturn && returnedOrder) {
      setWatchOrderNo(returnedOrder);
      setBillingReason(null);
      setBillingOpen(true);
      const cleanUrl = `${window.location.pathname}${window.location.hash}`;
      window.history.replaceState({}, '', cleanUrl);
    }
  }, []);

  const openBilling = useCallback((reason?: string) => {
    setExportMenuOpen(false);
    setReceiptOpen(false);
    setBillingReason(reason ?? null);
    setBillingOpen(true);
  }, []);

  const notify = useCallback((text: string, kind: 'ok' | 'error' = 'ok') => {
    setToast({ text, kind });
  }, []);

  // Close export popover on outside click / Escape
  useEffect(() => {
    if (!exportMenuOpen) return;
    const onPointerDown = (e: MouseEvent) => {
      if (exportWrapRef.current && !exportWrapRef.current.contains(e.target as Node)) {
        setExportMenuOpen(false);
      }
    };
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setExportMenuOpen(false);
    };
    document.addEventListener('mousedown', onPointerDown);
    document.addEventListener('keydown', onKeyDown);
    return () => {
      document.removeEventListener('mousedown', onPointerDown);
      document.removeEventListener('keydown', onKeyDown);
    };
  }, [exportMenuOpen]);

  useEffect(() => {
    if (job.kind !== 'running') return;
    setStageTick(Date.now());
    const id = setInterval(() => setStageTick(Date.now()), 1000);
    return () => clearInterval(id);
  }, [job.kind]);

  // ------------------------------------------------------------ backend
  const refreshBilling = useCallback(async (): Promise<BillingState | null> => {
    try {
      const data = await getBillingMe();
      setBilling(data);
      return data;
    } catch {
      return null;
    }
  }, []);

  const refreshHealth = useCallback(async () => {
    try {
      const h = await getHealth();
      setHealth(h);
      setHealthError(null);
      if (h.billing?.enabled) {
        setBilling((prev) => {
          if (prev === null) void refreshBilling();
          return prev;
        });
      }
    } catch (err) {
      setHealth(null);
      setHealthError(message(err));
    }
  }, [refreshBilling]);

  useEffect(() => {
    void refreshHealth();
    void refreshBilling();
    const timer = setInterval(refreshHealth, 8000);
    return () => clearInterval(timer);
  }, [refreshHealth, refreshBilling]);

  useEffect(() => {
    if (!toast) return;
    const timer = setTimeout(() => setToast(null), 3200);
    return () => clearTimeout(timer);
  }, [toast]);

  // ------------------------------------------------------------ versions + faces
  const patchVersion = useCallback((id: string, patch: Partial<Version>) => {
    setVersions((list) => list.map((v) => (v.id === id ? { ...v, ...patch } : v)));
  }, []);

  useEffect(() => {
    if (!current || current.faces !== undefined || detecting.current.has(current.id)) return;
    const v = current;
    detecting.current.add(v.id);
    detectFaces(v.canvas)
      .then((faces) => patchVersion(v.id, { faces }))
      .catch((err) => {
        setFaceError(message(err));
        patchVersion(v.id, { faces: null });
      })
      .finally(() => detecting.current.delete(v.id));
  }, [current, patchVersion]);

  // Edit ideas written for the photo on screen; null while loading. Cached per version.
  const [ideas, setIdeas] = useState<Record<string, SuggestResult>>({});
  const ideasRequested = useRef(new Set<string>());
  useEffect(() => {
    if (!current || ideasRequested.current.has(current.id)) return;
    const v = current;
    ideasRequested.current.add(v.id);
    canvasToBlob(shrink(v.canvas, 768), 'image/jpeg', 0.85)
      .then((blob) => getSuggestions(blob))
      .then((result) => setIdeas((all) => ({ ...all, [v.id]: result })))
      .catch(() => {
        ideasRequested.current.delete(v.id); // backend unreachable: try again next time this photo shows
      });
  }, [current]);
  const currentIdeas = current ? (ideas[current.id] ?? null) : null;

  const faceStatus: FaceStatus = !current
    ? { kind: 'idle' }
    : current.faces === undefined
      ? { kind: 'detecting' }
      : current.faces === null
        ? { kind: 'error', message: faceError || '人脸识别失败' }
        : { kind: 'found', count: current.faces.length };

  const selectVersion = useCallback((id: string) => {
    setCurrentId(id);
    setParams(ZERO_PARAMS);
  }, []);

  // Keyboard Undo / Redo across version filmstrip
  useEffect(() => {
    if (versions.length <= 1) return;
    const onKeyDown = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement | null;
      if (target && (target.tagName === 'INPUT' || target.tagName === 'TEXTAREA' || target.isContentEditable)) {
        return;
      }
      if (!(e.metaKey || e.ctrlKey) || e.key.toLowerCase() !== 'z') return;
      if (e.shiftKey) {
        if (canRedo) {
          e.preventDefault();
          selectVersion(versions[currentIndex + 1].id);
        }
      } else if (canUndo) {
        e.preventDefault();
        selectVersion(versions[currentIndex - 1].id);
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [versions, currentIndex, canUndo, canRedo, selectVersion]);

  // ------------------------------------------------------------ beauty renderer
  const getRenderer = useCallback((): BeautyRenderer | null => {
    if (rendererRef.current) return rendererRef.current;
    try {
      rendererRef.current = new BeautyRenderer();
      return rendererRef.current;
    } catch (err) {
      setRendererError(message(err));
      return null;
    }
  }, []);

  const currentCanvas = current?.canvas;
  const currentFaces = current?.faces;

  useEffect(() => {
    if (!currentCanvas || tab !== 'beauty') return;
    const renderer = getRenderer();
    if (!renderer) return;
    try {
      renderer.setImage(currentCanvas);
      renderer.setFaces(Array.isArray(currentFaces) ? currentFaces : []);
    } catch (err) {
      setRendererError(message(err));
    }
  }, [currentCanvas, currentFaces, tab, getRenderer]);

  useEffect(() => {
    if (!currentCanvas || tab !== 'beauty') return;
    if (window.matchMedia?.('(prefers-reduced-motion: reduce)').matches) {
      rendererRef.current?.render(params);
      return;
    }
    const frame = requestAnimationFrame(() => rendererRef.current?.render(params));
    return () => cancelAnimationFrame(frame);
  }, [params, tab, currentCanvas, currentFaces]);

  const beautyActive = tab === 'beauty' && !isZero(params) && !rendererError && rendererRef.current !== null;

  const addVersion = (v: Version) => {
    setVersions((list) => [...list, v]);
    setCurrentId(v.id);
  };

  const applyBeauty = () => {
    const renderer = rendererRef.current;
    if (!renderer || !current || isZero(params)) return;
    renderer.render(params);
    const summary = summarizeBeauty(params);
    addVersion(makeVersion(cloneCanvas(renderer.canvas), '美颜', current.id, summary, 'WebGL 本地实时渲染'));
    setParams(ZERO_PARAMS);
    setToast({ text: '已应用美颜并记入暗房小票', kind: 'ok' });
  };

  const switchTab = (next: Tab) => {
    if (next === tab) return;
    if (tab === 'beauty' && !isZero(params)) applyBeauty();
    setTab(next);
  };

  // ------------------------------------------------------------ loading photos
  const loadFile = useCallback(
    async (file: Blob, originNote?: string) => {
      if (versions.length > 1 && !window.confirm('更换照片会清空当前的编辑版本记录，确定继续吗？')) return;
      try {
        const canvas = await blobToCanvas(file);
        abortRef.current?.abort();
        const v = makeVersion(canvas, '原图', null, originNote ?? '导入原始底片', `${canvas.width} × ${canvas.height} px`);
        setVersions([v]);
        setCurrentId(v.id);
        setTicketNo(makeTicketNo());
        setParams(ZERO_PARAMS);
        setCompareTarget('parent');
        setReceiptOpen(false);
        setPendingEdit(null);
        setJob({ kind: 'idle' });
        setLoadError(null);
      } catch (err) {
        setLoadError(message(err));
        setToast({ text: message(err), kind: 'error' });
      }
    },
    [versions.length],
  );

  const loadSample = useCallback(
    async (sample: SamplePortrait) => {
      setLoadingSampleId(sample.id);
      try {
        const resp = await fetch(sample.src);
        if (!resp.ok) throw new Error('示例照片加载失败');
        const blob = await resp.blob();
        await loadFile(blob, `示例底片 · ${sample.label}`);
      } catch (err) {
        setLoadError(message(err));
        setToast({ text: message(err), kind: 'error' });
      } finally {
        setLoadingSampleId(null);
      }
    },
    [loadFile],
  );

  const returnToEntry = () => {
    if (!current) return;
    if (versions.length > 1 && !window.confirm('返回首页会清空当前的编辑版本记录，确定继续吗？')) return;
    abortRef.current?.abort();
    setVersions([]);
    setCurrentId(null);
    setParams(ZERO_PARAMS);
    setReceiptOpen(false);
    setPendingEdit(null);
    setExportMenuOpen(false);
    setJob({ kind: 'idle' });
  };

  useEffect(() => {
    const onPaste = (e: ClipboardEvent) => {
      const item = Array.from(e.clipboardData?.items ?? []).find((i) => i.type.startsWith('image/'));
      const file = item?.getAsFile();
      if (file) {
        e.preventDefault();
        void loadFile(file, '剪贴板粘贴底片');
      }
    };
    document.addEventListener('paste', onPaste);
    return () => document.removeEventListener('paste', onPaste);
  }, [loadFile]);

  const onDropPhoto = (e: DragEvent) => {
    e.preventDefault();
    setWorkspaceDragOver(false);
    const file = e.dataTransfer.files[0];
    if (file) void loadFile(file, file.name);
  };

  // ------------------------------------------------------------ selectable engines
  const engines: EngineOption[] = health?.engines?.length
    ? health.engines
    : health
      ? [
          {
            id: health.default_engine ?? health.engine,
            label: health.label ?? ENGINE_NAMES[health.engine] ?? health.engine,
            model: health.engine,
            ready: health.ready,
            detail: health.detail,
            remote: Boolean(health.remote),
            supports_seed: health.supports_seed !== false,
          },
        ]
      : [];

  const selectedEngine: EngineOption | null =
    engines.find((e) => e.id === selectedEngineId) ??
    engines.find((e) => e.id === health?.default_engine && e.ready) ??
    engines.find((e) => e.ready) ??
    engines[0] ??
    null;

  const selectedModel = (() => {
    if (!selectedEngine) return '';
    const saved = modelByEngine[selectedEngine.id];
    if (saved && (!selectedEngine.models || selectedEngine.models.includes(saved))) return saved;
    return selectedEngine.model;
  })();

  const handleSelectEngine = (engineId: string) => {
    setSelectedEngineId(engineId);
    try {
      localStorage.setItem(ENGINE_STORAGE_KEY, engineId);
    } catch {
      // ignore
    }
  };

  const handleSelectModel = (model: string) => {
    if (!selectedEngine) return;
    setModelByEngine((prev) => ({ ...prev, [selectedEngine.id]: model }));
  };

  // ------------------------------------------------------------ one-sentence edit
  // With more than one version, ask which one to edit before starting.
  const requestEdit = (r: EditRequest) => {
    if (!current) return;
    if (billing?.enabled && billing.credits <= 0) {
      openBilling('AI 改图次数不足，请先通过支付宝购买次数包（单次 ¥0.99 起）。');
      return;
    }
    if (versions.length > 1) setPendingEdit(r);
    else void startEdit(r, current, []);
  };

  const startEdit = async (
    { prompt, seed, lockFeatures, engine, model }: EditRequest,
    source: Version,
    refs: Version[],
  ) => {
    if (source.id !== current?.id) setCurrentId(source.id);
    const usedEngine = engines.find((e) => e.id === engine) ?? selectedEngine;
    const controller = new AbortController();
    abortRef.current = controller;
    setJob({ kind: 'running', job: null, startedAt: Date.now() });
    try {
      const upload = await canvasToBlob(source.canvas, 'image/jpeg', 0.95);
      const extra =
        refs.length > 0
          ? {
              baseLabel: versionNo(source.id),
              refs: await Promise.all(
                refs.map(async (r) => ({ blob: await canvasToBlob(shrink(r.canvas, 1024), 'image/jpeg', 0.9), label: versionNo(r.id) })),
              ),
            }
          : undefined;
      const { job: info, blob } = await runEdit(
        upload,
        prompt,
        seed,
        (j) => {
          setJob((s) => (s.kind === 'running' ? { ...s, job: j } : s));
          if (typeof j.remaining_credits === 'number') {
            setBilling((prev) => (prev ? { ...prev, credits: j.remaining_credits! } : prev));
          }
        },
        controller.signal,
        engine,
        model,
        Array.isArray(source.faces) && source.faces.length > 0,
        extra,
      );
      let canvas = await blobToCanvas(blob);
      let faces: Face[] | undefined;
      let note: string | undefined;
      if (lockFeatures) {
        try {
          const sourceFaces = Array.isArray(source.faces) ? source.faces : await detectFaces(source.canvas);
          if (sourceFaces.length === 0) {
            note = '原图没有识别到人脸，这次没有锁定五官。';
          } else {
            faces = await detectFaces(canvas);
            const { canvas: pasted, report } = pasteOriginalFaces(source.canvas, sourceFaces, canvas, faces);
            canvas = pasted;
            if (report.skipped > 0) {
              note =
                report.pasted > 0
                  ? `有 ${report.skipped} 张脸姿态变化太大，没有锁定。`
                  : '脸的角度或表情变化太大，这次没有锁定五官。';
            }
          }
        } catch (err) {
          note = `锁定五官失败：${message(err)}`;
        }
      }
      const refLabels = extra ? extra.refs.map((r) => r.label).join('、') : null;
      const metaParts = [
        model || usedEngine?.model || usedEngine?.label,
        lockFeatures ? '锁定五官' : '自由生成',
        refLabels ? `参考 ${refLabels}` : null,
        info.seed !== null ? `Seed ${info.seed}` : null,
      ].filter(Boolean);
      const engineTag = usedEngine?.label ? `[${usedEngine.label}] ` : '';
      const refTag = refLabels ? `（参考 ${refLabels}）` : '';
      const v = makeVersion(canvas, '改图', source.id, `${engineTag}${prompt}${refTag}`, metaParts.join(' · '));
      if (faces) v.faces = faces;
      addVersion(v);
      setJob({ kind: 'done', seed: info.seed, note, engineLabel: usedEngine?.label });
      setToast({ text: usedEngine ? `${usedEngine.label} 改图已完成` : 'AI 改图已完成', kind: 'ok' });
    } catch (err) {
      if (err instanceof DOMException && err.name === 'AbortError') {
        setJob({ kind: 'idle' });
      } else if (err instanceof ApiError && err.status === 402) {
        setJob({ kind: 'idle' });
        openBilling(err.message);
      } else {
        setJob({ kind: 'error', message: message(err) });
      }
    } finally {
      if (abortRef.current === controller) abortRef.current = null;
      if (billing?.enabled) void refreshBilling();
    }
  };

  // ------------------------------------------------------------ download
  const download = async (format: 'jpg' | 'png') => {
    if (!current) return;
    setExportMenuOpen(false);
    const canvas = beautyActive && rendererRef.current ? cloneCanvas(rendererRef.current.canvas) : current.canvas;
    const mime = format === 'png' ? 'image/png' : 'image/jpeg';
    const blob = await canvasToBlob(canvas, mime, format === 'jpg' ? 0.95 : undefined);
    const stamp = new Date().toISOString().slice(0, 19).replace(/[-:T]/g, '');
    downloadBlob(blob, `aipitu-${stamp}.${format}`);
    setToast({ text: format === 'png' ? '已导出无损 PNG 照片' : '已导出高清 JPG 照片', kind: 'ok' });
  };

  const receiptEntries: ReceiptEntry[] = useMemo(
    () =>
      versions.map((v, i) => ({
        id: v.id,
        index: i + 1,
        label: v.label,
        detail: v.note ?? (i === 0 ? '原始底片' : '本地保存'),
        meta: v.receiptMeta,
        active: v.id === currentId,
      })),
    [versions, currentId],
  );

  // ------------------------------------------------------------ render
  const anyReady = engines.some((e) => e.ready) || Boolean(health?.ready);
  const activeEngineReady = selectedEngine ? selectedEngine.ready : Boolean(health?.ready);
  const backendState = activeEngineReady ? 'ok' : health ? 'wait' : 'off';
  const backendText = selectedEngine
    ? selectedEngine.ready
      ? selectedEngine.label
      : `${selectedEngine.label} · 未就绪`
    : anyReady
      ? health?.label ?? ENGINE_NAMES[health?.engine ?? ''] ?? health?.engine ?? '已连接'
      : health
        ? '后端准备中'
        : '后端未连接';

  const canToggleCompareTarget = Boolean(
    !beautyActive && parent && original && parent.id !== original.id && current && current.id !== original.id,
  );
  const effectiveBefore = canToggleCompareTarget && compareTarget === 'original' ? original : parent;

  const stageProcessing =
    job.kind === 'running'
      ? {
          progress: job.job?.progress ?? 0.06,
          status: formatJobStatus(job.job, job.startedAt, stageTick),
        }
      : null;

  let stage = null;
  if (current) {
    const renderer = rendererRef.current;
    stage =
      beautyActive && renderer ? (
        <Stage
          after={renderer.canvas}
          before={current.canvas}
          beforeLabel="美颜前"
          afterLabel="美颜后"
          backdrop={backdrop}
          onBackdropChange={setBackdrop}
          processing={stageProcessing}
        />
      ) : (
        <Stage
          after={current.canvas}
          before={effectiveBefore?.canvas ?? null}
          beforeLabel={effectiveBefore?.label}
          afterLabel={current.label}
          backdrop={backdrop}
          onBackdropChange={setBackdrop}
          compareTarget={compareTarget}
          canToggleCompareTarget={canToggleCompareTarget}
          onToggleCompareTarget={() => setCompareTarget((t) => (t === 'parent' ? 'original' : 'parent'))}
          processing={stageProcessing}
        />
      );
  }

  return (
    <div className="app">
      <header className="topbar">
        <div className="topbar-left">
          {current ? (
            <button
              id="btn-brand-home"
              type="button"
              className="brand brand-btn"
              title="返回光桌首页"
              onClick={returnToEntry}
            >
              <CheckerMark />
              <span className="brand-text">
                <span className="brand-name">AI P图</span>
                <span className="brand-sub">Atelier</span>
              </span>
            </button>
          ) : (
            <div className="brand">
              <CheckerMark />
              <span className="brand-text">
                <span className="brand-name">AI P图</span>
                <span className="brand-sub">Atelier</span>
              </span>
            </div>
          )}

          {current && (
            <div className="photo-meta" aria-label="当前照片信息">
              <span className="photo-meta-dim">
                {current.canvas.width} × {current.canvas.height}
              </span>
              <span className="photo-meta-ver">{current.label}</span>
            </div>
          )}
        </div>

        <div className="topbar-center">
          {current && versions.length > 1 && (
            <div className="history-nav-group" role="group" aria-label="版本回退与前进">
              <button
                id="btn-undo"
                type="button"
                className="btn-ghost"
                disabled={!canUndo}
                title="回到上一版本 (Ctrl/⌘ + Z)"
                onClick={() => canUndo && selectVersion(versions[currentIndex - 1].id)}
              >
                <IconUndo size={14} />
                <span>上一步</span>
              </button>
              <span className="nav-slash" aria-hidden="true">
                /
              </span>
              <button
                id="btn-redo"
                type="button"
                className="btn-ghost"
                disabled={!canRedo}
                title="前往下一版本 (Ctrl/⌘ + Shift + Z)"
                onClick={() => canRedo && selectVersion(versions[currentIndex + 1].id)}
              >
                <IconRedo size={14} />
                <span>下一步</span>
              </button>
            </div>
          )}
        </div>

        <div className="topbar-actions">
          <button
            id="btn-backend-status"
            type="button"
            className={`status-btn status-${backendState}`}
            title={healthError ?? health?.detail ?? '点击刷新改图后端状态'}
            onClick={() => {
              void refreshHealth();
              void refreshBilling();
            }}
          >
            <span className="status-dot" aria-hidden="true" />
            <span className="status-text">{backendText}</span>
          </button>

          {billing?.enabled && (
            <button
              id="btn-credits"
              type="button"
              className={`credits-btn${billing.credits <= 0 ? ' is-empty' : ''}`}
              title="查看 AI 改图次数余额、订单记录或使用支付宝充值"
              onClick={() => openBilling()}
            >
              <IconWallet size={14} />
              <span className="credits-count">{billing.credits} 次</span>
              <span className="credits-cta btn-label-hide-sm">充值</span>
            </button>
          )}

          {current && (
            <>
              <button
                id="btn-receipt-toggle"
                type="button"
                className={`receipt-trigger${receiptOpen ? ' is-open' : ''}`}
                aria-expanded={receiptOpen}
                aria-controls="darkroom-receipt-drawer"
                aria-label="展开暗房修图小票"
                title="拉出本次暗房修图配方小票"
                onClick={() => {
                  setExportMenuOpen(false);
                  setReceiptOpen((v) => !v);
                }}
              >
                <IconReceipt size={15} />
                <span className="btn-label-hide-sm">修图小票</span>
                {(versions.length > 1 || !isZero(params)) && <span className="receipt-badge-dot" aria-hidden="true" />}
              </button>

              <button
                id="btn-replace-photo"
                type="button"
                aria-label="换照片"
                title="打开另一张本地照片"
                onClick={() => fileInput.current?.click()}
              >
                <IconImage size={15} />
                <span className="btn-label-hide-sm">换照片</span>
              </button>

              <div className="export-wrap" ref={exportWrapRef}>
                <button
                  id="btn-export-toggle"
                  type="button"
                  className="btn-primary"
                  aria-haspopup="menu"
                  aria-expanded={exportMenuOpen}
                  onClick={() => {
                    setReceiptOpen(false);
                    setExportMenuOpen((v) => !v);
                  }}
                >
                  <IconDownload size={15} />
                  <span>导出</span>
                  <IconChevronDown size={13} />
                </button>
                {exportMenuOpen && (
                  <div className="export-menu" role="menu" aria-label="导出格式">
                    <button
                      id="btn-export-jpg"
                      type="button"
                      className="export-option"
                      role="menuitem"
                      onClick={() => void download('jpg')}
                    >
                      <span>高清 JPG</span>
                      <span className="export-option-meta">95% 品质</span>
                    </button>
                    <button
                      id="btn-export-png"
                      type="button"
                      className="export-option"
                      role="menuitem"
                      onClick={() => void download('png')}
                    >
                      <span>无损 PNG</span>
                      <span className="export-option-meta">原画质</span>
                    </button>
                  </div>
                )}
              </div>
            </>
          )}
        </div>

        {current && (
          <DarkroomReceipt
            open={receiptOpen}
            onClose={() => setReceiptOpen(false)}
            ticketNo={ticketNo}
            width={current.canvas.width}
            height={current.canvas.height}
            faceCount={Array.isArray(current.faces) ? current.faces.length : null}
            liveParams={params}
            entries={receiptEntries}
            onCopySuccess={() => setToast({ text: '已复制暗房修图配方到剪贴板', kind: 'ok' })}
          />
        )}
      </header>

      {!current ? (
        <DropZone
          onFile={(f) => void loadFile(f)}
          onSelectSample={(s) => void loadSample(s)}
          loadingSampleId={loadingSampleId}
          error={loadError}
        />
      ) : (
        <div className="workspace">
          <h1 className="sr-only">AI P图 Atelier 温润纸感人像精修工作台</h1>
          <main
            className="main-column"
            onDragOver={(e) => {
              e.preventDefault();
              setWorkspaceDragOver(true);
            }}
            onDragLeave={(e) => {
              if (e.currentTarget === e.target) setWorkspaceDragOver(false);
            }}
            onDrop={onDropPhoto}
          >
            {stage}
            {workspaceDragOver && (
              <div className="stage-drag-overlay" aria-hidden="true">
                松开手指，放入新的底片
              </div>
            )}
            <HistoryStrip
              items={versions}
              currentId={currentId}
              onSelect={selectVersion}
              canUndo={canUndo}
              canRedo={canRedo}
              onUndo={() => canUndo && selectVersion(versions[currentIndex - 1].id)}
              onRedo={() => canRedo && selectVersion(versions[currentIndex + 1].id)}
            />
          </main>

          <aside className="panel" aria-label="精修工具栏">
            <div className="tabs" role="tablist" aria-label="编辑模式">
              <button
                type="button"
                role="tab"
                id="tab-beauty"
                className="tab-btn"
                aria-controls="panel-beauty"
                aria-selected={tab === 'beauty'}
                onClick={() => switchTab('beauty')}
              >
                <IconSparkles size={14} />
                <span>实时美颜</span>
              </button>
              <button
                type="button"
                role="tab"
                id="tab-edit"
                className="tab-btn"
                aria-controls="panel-edit"
                aria-selected={tab === 'edit'}
                onClick={() => switchTab('edit')}
              >
                <IconWand size={14} />
                <span>一句话改图</span>
              </button>
            </div>

            <section
              className="panel-scroll"
              role="tabpanel"
              id="panel-beauty"
              aria-labelledby="tab-beauty"
              hidden={tab !== 'beauty'}
            >
              <BeautyPanel
                params={params}
                onChange={setParams}
                onApply={applyBeauty}
                faceStatus={faceStatus}
                onRetryFaces={() => current && patchVersion(current.id, { faces: undefined })}
                rendererError={rendererError}
              />
            </section>

            <section
              className="panel-scroll"
              role="tabpanel"
              id="panel-edit"
              aria-labelledby="tab-edit"
              hidden={tab !== 'edit'}
            >
              <EditPanel
                health={health}
                healthError={healthError}
                engines={engines}
                selectedEngine={selectedEngine}
                selectedModel={selectedModel}
                onSelectEngine={handleSelectEngine}
                onSelectModel={handleSelectModel}
                hasImage={Boolean(current)}
                ideas={currentIdeas}
                billing={billing}
                onOpenBilling={openBilling}
                job={job}
                onSubmit={requestEdit}
                onCancel={() => abortRef.current?.abort()}
                onBackendChange={() => {
                  void refreshHealth();
                  void refreshBilling();
                }}
              />
            </section>
          </aside>
        </div>
      )}

      {pendingEdit && current && (
        <BasePicker
          options={versions}
          initialId={current.id}
          prompt={pendingEdit.prompt}
          maxRefs={(engines.find((e) => e.id === pendingEdit.engine) ?? selectedEngine)?.max_refs ?? 0}
          engineLabel={(engines.find((e) => e.id === pendingEdit.engine) ?? selectedEngine)?.label ?? ''}
          onCancel={() => setPendingEdit(null)}
          onConfirm={(id, refIds, prompt) => {
            const source = versions.find((v) => v.id === id);
            const refs = versions.filter((v) => refIds.includes(v.id));
            const request = { ...pendingEdit, prompt };
            setPendingEdit(null);
            if (source) void startEdit(request, source, refs);
          }}
        />
      )}

      <BillingModal
        open={billingOpen}
        billing={billing}
        watchOrderNo={watchOrderNo}
        reason={billingReason}
        onClose={() => {
          setBillingOpen(false);
          setBillingReason(null);
        }}
        onClearWatchOrder={() => setWatchOrderNo(null)}
        onRefreshBilling={refreshBilling}
        onNotify={notify}
      />

      <input
        ref={fileInput}
        id="input-photo-replace"
        type="file"
        accept="image/jpeg,image/png,image/webp"
        hidden
        onChange={(e) => {
          const file = e.target.files?.[0];
          if (file) void loadFile(file, file.name);
          e.target.value = '';
        }}
      />

      {toast && (
        <div
          className={toast.kind === 'error' ? 'toast toast-error' : 'toast'}
          role={toast.kind === 'error' ? 'alert' : 'status'}
          aria-live="polite"
        >
          {toast.kind === 'error' ? <IconAlert size={14} /> : <IconCheck size={14} />}
          <span>{toast.text}</span>
        </div>
      )}
    </div>
  );
}
