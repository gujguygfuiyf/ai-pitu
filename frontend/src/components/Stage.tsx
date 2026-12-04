import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type KeyboardEvent,
  type PointerEvent,
  type WheelEvent,
} from 'react';
import { CheckerProgress } from './Checker';
import { IconEye, IconSplitArrows, IconZoomIn, IconZoomOut } from './Icons';

export type StageBackdrop = 'darkroom' | 'neutral' | 'lightbox';

export type StageProcessing = {
  progress: number;
  status: string;
} | null;

type Props = {
  after: HTMLCanvasElement;
  before?: HTMLCanvasElement | null;
  beforeLabel?: string;
  afterLabel?: string;
  backdrop: StageBackdrop;
  onBackdropChange: (next: StageBackdrop) => void;
  compareTarget?: 'parent' | 'original';
  canToggleCompareTarget?: boolean;
  onToggleCompareTarget?: () => void;
  processing?: StageProcessing;
};

const MIN_ZOOM = 1;
const MAX_ZOOM = 3;

/** Calibrated studio canvas viewport with draggable split curtain, hold-to-peek, zoom/pan, and backdrop calibration. */
export function Stage({
  after,
  before,
  beforeLabel = '之前',
  afterLabel = '现在',
  backdrop,
  onBackdropChange,
  compareTarget = 'parent',
  canToggleCompareTarget = false,
  onToggleCompareTarget,
  processing = null,
}: Props) {
  const viewportRef = useRef<HTMLDivElement>(null);
  const frameRef = useRef<HTMLDivElement>(null);
  const beforeRef = useRef<HTMLDivElement>(null);
  const afterRef = useRef<HTMLDivElement>(null);

  const [box, setBox] = useState({ width: 0, height: 0 });
  const [split, setSplit] = useState(0.5);
  const [splitEnabled, setSplitEnabled] = useState(true);
  const [peeking, setPeeking] = useState(false);
  const [zoom, setZoom] = useState(1);
  const [pan, setPan] = useState({ x: 0, y: 0 });

  const dragMode = useRef<'none' | 'split' | 'pan'>('none');
  const panOrigin = useRef({ x: 0, y: 0, panX: 0, panY: 0 });

  const hasBefore = Boolean(before && before !== after);
  const showSplit = hasBefore && splitEnabled && !peeking;

  // Fit the photo cleanly inside the stage viewport while preserving exact aspect ratio.
  useLayoutEffect(() => {
    const area = viewportRef.current;
    if (!area) return;
    const fit = () => {
      const padX = 56;
      const padY = 94;
      const w = Math.max(80, area.clientWidth - padX);
      const h = Math.max(80, area.clientHeight - padY);
      const scale = Math.min(w / after.width, h / after.height, 1.6);
      setBox({
        width: Math.max(1, Math.floor(after.width * scale)),
        height: Math.max(1, Math.floor(after.height * scale)),
      });
    };
    fit();
    const ro = new ResizeObserver(fit);
    ro.observe(area);
    return () => ro.disconnect();
  }, [after, after.width, after.height]);

  // Mount externally owned canvases directly so 60fps WebGL rendering avoids extra copies.
  useLayoutEffect(() => {
    afterRef.current?.replaceChildren(after);
    if (hasBefore && before) beforeRef.current?.replaceChildren(before);
    else beforeRef.current?.replaceChildren();
  }, [after, before, hasBefore]);

  useEffect(() => {
    setSplit(0.5);
    setPeeking(false);
  }, [before]);

  // Reset pan when zoomed back to fit.
  useEffect(() => {
    if (zoom <= 1) setPan({ x: 0, y: 0 });
  }, [zoom]);

  // Hold Spacebar anywhere outside form inputs to peek at the original image.
  useEffect(() => {
    if (!hasBefore) return;
    const isTyping = (target: EventTarget | null) => {
      if (!(target instanceof HTMLElement)) return false;
      const tag = target.tagName;
      return tag === 'INPUT' || tag === 'TEXTAREA' || target.isContentEditable;
    };
    const onDown = (e: globalThis.KeyboardEvent) => {
      if (e.code === 'Space' && !e.repeat && !isTyping(e.target)) {
        e.preventDefault();
        setPeeking(true);
      }
    };
    const onUp = (e: globalThis.KeyboardEvent) => {
      if (e.code === 'Space') setPeeking(false);
    };
    const onBlur = () => setPeeking(false);
    window.addEventListener('keydown', onDown);
    window.addEventListener('keyup', onUp);
    window.addEventListener('blur', onBlur);
    return () => {
      window.removeEventListener('keydown', onDown);
      window.removeEventListener('keyup', onUp);
      window.removeEventListener('blur', onBlur);
    };
  }, [hasBefore]);

  const moveSplitTo = useCallback((clientX: number) => {
    const rect = frameRef.current?.getBoundingClientRect();
    if (!rect || rect.width === 0) return;
    setSplit(Math.min(1, Math.max(0, (clientX - rect.left) / rect.width)));
  }, []);

  const onFramePointerDown = (e: PointerEvent<HTMLDivElement>) => {
    const target = e.target as HTMLElement;
    const hitDivider = Boolean(target.closest('.divider'));

    if (showSplit && (hitDivider || zoom === 1)) {
      dragMode.current = 'split';
      e.currentTarget.setPointerCapture(e.pointerId);
      moveSplitTo(e.clientX);
      return;
    }

    if (zoom > 1) {
      dragMode.current = 'pan';
      panOrigin.current = { x: e.clientX, y: e.clientY, panX: pan.x, panY: pan.y };
      e.currentTarget.setPointerCapture(e.pointerId);
    }
  };

  const onFramePointerMove = (e: PointerEvent<HTMLDivElement>) => {
    if (dragMode.current === 'split') {
      moveSplitTo(e.clientX);
    } else if (dragMode.current === 'pan') {
      const dx = e.clientX - panOrigin.current.x;
      const dy = e.clientY - panOrigin.current.y;
      setPan({ x: panOrigin.current.panX + dx, y: panOrigin.current.panY + dy });
    }
  };

  const onFramePointerUp = () => {
    dragMode.current = 'none';
  };

  const onDividerKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    const step = e.shiftKey ? 0.1 : 0.02;
    if (e.key === 'ArrowLeft') setSplit((s) => Math.max(0, s - step));
    else if (e.key === 'ArrowRight') setSplit((s) => Math.min(1, s + step));
    else if (e.key === 'Home') setSplit(0);
    else if (e.key === 'End') setSplit(1);
    else return;
    e.preventDefault();
  };

  const adjustZoom = (delta: number) => {
    setZoom((z) => {
      const next = Math.round(Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, z + delta)) * 100) / 100;
      return next;
    });
  };

  const onWheel = (e: WheelEvent<HTMLDivElement>) => {
    if (!e.ctrlKey && !e.metaKey) return;
    e.preventDefault();
    adjustZoom(e.deltaY < 0 ? 0.25 : -0.25);
  };

  const frameClass = [
    'frame',
    showSplit && zoom === 1 ? 'comparing' : '',
    zoom > 1 ? 'panning' : '',
  ]
    .filter(Boolean)
    .join(' ');

  const afterClip = peeking
    ? 'inset(0 0 0 100%)'
    : showSplit
      ? `inset(0 0 0 ${split * 100}%)`
      : undefined;

  return (
    <div id="studio-stage" className={`stage stage-backdrop-${backdrop}`} onWheel={onWheel}>
      <div className="stage-viewport" ref={viewportRef}>
        <div
          ref={frameRef}
          className={frameClass}
          style={{
            width: box.width,
            height: box.height,
            transform: `translate3d(${pan.x}px, ${pan.y}px, 0) scale(${zoom})`,
          }}
          onPointerDown={onFramePointerDown}
          onPointerMove={onFramePointerMove}
          onPointerUp={onFramePointerUp}
          onPointerCancel={onFramePointerUp}
        >
          {hasBefore && <div className="layer" ref={beforeRef} />}
          <div className="layer" ref={afterRef} style={afterClip ? { clipPath: afterClip } : undefined} />

          {showSplit && (
            <>
              <div
                id="stage-split-divider"
                className="divider"
                style={{ left: `${split * 100}%` }}
                role="slider"
                tabIndex={0}
                aria-label="拖动对比前后"
                aria-valuemin={0}
                aria-valuemax={100}
                aria-valuenow={Math.round(split * 100)}
                onKeyDown={onDividerKeyDown}
              >
                <span className="divider-hit" aria-hidden="true" />
                <span className="divider-grip" aria-hidden="true">
                  <IconSplitArrows size={15} />
                </span>
              </div>
              <span className={`frame-tag frame-tag-left${split < 0.14 ? ' is-hidden' : ''}`}>{beforeLabel}</span>
              <span className={`frame-tag frame-tag-right${split > 0.86 ? ' is-hidden' : ''}`}>{afterLabel}</span>
            </>
          )}
        </div>
      </div>

      {peeking && hasBefore && (
        <div className="peek-banner" role="status">
          正在按住预览 · {beforeLabel}
        </div>
      )}

      {processing && (
        <div className="stage-processing" role="status" aria-live="polite">
          <div className="stage-processing-card">
            <div className="stage-processing-head">
              <span>AI 正在改图</span>
              <span className="stage-processing-pct">{Math.round(processing.progress * 100)}%</span>
            </div>
            <CheckerProgress progress={processing.progress} label="AI 改图进度" />
            <p className="stage-processing-sub">{processing.status}</p>
          </div>
        </div>
      )}

      {/* Floating Calibrated Studio Utility HUD */}
      <div className="stage-hud" role="toolbar" aria-label="画布视图控制">
        <div className="backdrop-swatches" role="group" aria-label="背景明度校准">
          <button
            id="btn-backdrop-darkroom"
            type="button"
            className="backdrop-swatch swatch-darkroom"
            aria-label="暗房深灰背景"
            aria-pressed={backdrop === 'darkroom'}
            title="暗房深灰背景"
            onClick={() => onBackdropChange('darkroom')}
          />
          <button
            id="btn-backdrop-neutral"
            type="button"
            className="backdrop-swatch swatch-neutral"
            aria-label="18% 中灰标准背景"
            aria-pressed={backdrop === 'neutral'}
            title="18% 标准中灰（色卡校准）"
            onClick={() => onBackdropChange('neutral')}
          />
          <button
            id="btn-backdrop-lightbox"
            type="button"
            className="backdrop-swatch swatch-lightbox"
            aria-label="浅灰灯箱背景"
            aria-pressed={backdrop === 'lightbox'}
            title="浅灰灯箱背景"
            onClick={() => onBackdropChange('lightbox')}
          />
        </div>

        {hasBefore && (
          <>
            <span className="stage-hud-sep" aria-hidden="true" />
            <button
              id="btn-toggle-split"
              type="button"
              className="hud-btn"
              aria-pressed={splitEnabled}
              title="切换分屏对比线"
              onClick={() => setSplitEnabled((v) => !v)}
            >
              <IconSplitArrows size={14} />
              <span className="hud-btn-label">分屏</span>
            </button>

            <button
              id="btn-peek-before"
              type="button"
              className="hud-btn"
              aria-pressed={peeking}
              title="按住查看对比前的画面（快捷键：按住空格）"
              onPointerDown={(e) => {
                e.currentTarget.setPointerCapture(e.pointerId);
                setPeeking(true);
              }}
              onPointerUp={() => setPeeking(false)}
              onPointerCancel={() => setPeeking(false)}
              onLostPointerCapture={() => setPeeking(false)}
            >
              <IconEye size={14} />
              <span className="hud-btn-label">按住看原图</span>
            </button>

            {canToggleCompareTarget && onToggleCompareTarget && (
              <button
                id="btn-compare-target"
                type="button"
                className="hud-btn"
                title="切换对比基准：上一步版本或原始底片"
                onClick={onToggleCompareTarget}
              >
                <span>{compareTarget === 'original' ? '对照原图' : '对照上一步'}</span>
              </button>
            )}
          </>
        )}

        <span className="stage-hud-sep" aria-hidden="true" />
        <button
          id="btn-zoom-out"
          type="button"
          className="hud-btn"
          aria-label="缩小"
          disabled={zoom <= MIN_ZOOM}
          onClick={() => adjustZoom(-0.25)}
        >
          <IconZoomOut size={14} />
        </button>
        <button
          id="btn-zoom-reset"
          type="button"
          className="hud-btn hud-mono"
          title="点击重置缩放"
          onClick={() => {
            setZoom(1);
            setPan({ x: 0, y: 0 });
          }}
        >
          {zoom === 1 ? '适配' : `${Math.round(zoom * 100)}%`}
        </button>
        <button
          id="btn-zoom-in"
          type="button"
          className="hud-btn"
          aria-label="放大"
          disabled={zoom >= MAX_ZOOM}
          onClick={() => adjustZoom(0.25)}
        >
          <IconZoomIn size={14} />
        </button>
      </div>
    </div>
  );
}
