import { useCallback, useRef, useState, type DragEvent, type KeyboardEvent, type PointerEvent } from 'react';
import { IconAlert, IconFaceScan, IconLock, IconShield, IconSplitArrows, IconUpload } from './Icons';

export type SamplePortrait = {
  id: string;
  label: string;
  src: string;
};

const SAMPLES: SamplePortrait[] = [
  { id: 'studio', label: '窗边人像', src: '/samples/studio-portrait.jpg' },
  { id: 'street', label: '街拍人像', src: '/samples/street-portrait.jpg' },
];

type Props = {
  onFile: (file: Blob) => void;
  onSelectSample: (sample: SamplePortrait) => void;
  loadingSampleId: string | null;
  error: string | null;
};

/** Studio Light-Table Entry: interactive real before/after demonstration + optical viewfinder drop target. */
export function DropZone({ onFile, onSelectSample, loadingSampleId, error }: Props) {
  const inputRef = useRef<HTMLInputElement>(null);
  const frameRef = useRef<HTMLDivElement>(null);
  const dragging = useRef(false);
  const [over, setOver] = useState(false);
  const [split, setSplit] = useState(0.46);

  const onDrop = (e: DragEvent) => {
    e.preventDefault();
    setOver(false);
    const file = e.dataTransfer.files[0];
    if (file) onFile(file);
  };

  const moveSplit = useCallback((clientX: number) => {
    const rect = frameRef.current?.getBoundingClientRect();
    if (!rect || rect.width === 0) return;
    setSplit(Math.min(0.95, Math.max(0.05, (clientX - rect.left) / rect.width)));
  }, []);

  const onPointerDown = (e: PointerEvent<HTMLDivElement>) => {
    dragging.current = true;
    e.currentTarget.setPointerCapture(e.pointerId);
    moveSplit(e.clientX);
  };

  const onPointerMove = (e: PointerEvent<HTMLDivElement>) => {
    if (dragging.current) moveSplit(e.clientX);
  };

  const onPointerUp = () => {
    dragging.current = false;
  };

  const onKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    const step = e.shiftKey ? 0.1 : 0.03;
    if (e.key === 'ArrowLeft') setSplit((s) => Math.max(0.05, s - step));
    else if (e.key === 'ArrowRight') setSplit((s) => Math.min(0.95, s + step));
    else return;
    e.preventDefault();
  };

  return (
    <main
      id="dropzone-entry"
      className={over ? 'dropzone-page is-over' : 'dropzone-page'}
      onDragOver={(e) => {
        e.preventDefault();
        setOver(true);
      }}
      onDragLeave={(e) => {
        if (e.currentTarget === e.target) setOver(false);
      }}
      onDrop={onDrop}
    >
      <div className="dropzone-shell">
        {/* Left: Real interactive photographic before/after demonstration */}
        <section className="showcase-col" aria-label="效果演示与示例人像">
          <div
            ref={frameRef}
            id="showcase-compare"
            className="showcase-frame"
            role="slider"
            tabIndex={0}
            aria-label="拖动查看示例人像改图前后对比"
            aria-valuemin={5}
            aria-valuemax={95}
            aria-valuenow={Math.round(split * 100)}
            onPointerDown={onPointerDown}
            onPointerMove={onPointerMove}
            onPointerUp={onPointerUp}
            onPointerCancel={onPointerUp}
            onKeyDown={onKeyDown}
          >
            <img
              className="showcase-img"
              src="/samples/studio-portrait.jpg"
              alt="窗边自然光人像原片"
              draggable={false}
            />
            <img
              className="showcase-img"
              src="/samples/studio-portrait-seaside.jpg"
              alt="AI 一句话改图后的海边日落效果"
              style={{ clipPath: `inset(0 0 0 ${split * 100}%)` }}
              draggable={false}
            />
            <div className="showcase-divider" style={{ left: `${split * 100}%` }}>
              <span className="showcase-knob" aria-hidden="true">
                <IconSplitArrows size={15} />
              </span>
            </div>
            <span className="showcase-tag showcase-tag-left" style={{ opacity: split < 0.18 ? 0 : 1 }}>
              原片
            </span>
            <span className="showcase-tag showcase-tag-right" style={{ opacity: split > 0.82 ? 0 : 1 }}>
              改图后
            </span>
            <div className="showcase-caption">
              <span className="showcase-caption-prompt">“把背景换成海边日落，人物保持不变”</span>
              <span className="showcase-caption-badge">
                <IconLock size={12} />
                锁定五官
              </span>
            </div>
          </div>

          <div className="sample-bar">
            <span className="sample-bar-label">手边没有照片？直接试一张示例人像</span>
            <div className="sample-list">
              {SAMPLES.map((sample) => (
                <button
                  key={sample.id}
                  id={`sample-btn-${sample.id}`}
                  type="button"
                  className="sample-btn"
                  disabled={loadingSampleId !== null}
                  onClick={() => onSelectSample(sample)}
                >
                  <img className="sample-thumb" src={sample.src} alt="" />
                  <span>{loadingSampleId === sample.id ? '载入中…' : sample.label}</span>
                </button>
              ))}
            </div>
          </div>
        </section>

        {/* Right: Studio Intake & Optical Viewfinder Drop Target */}
        <section className="intake-col" aria-label="导入照片">
          <div className="intake-header">
            <p className="intake-kicker">PORTRAIT STUDIO · WEBGL &amp; AI EDIT</p>
            <h1>放一张照片进来</h1>
            <p className="intake-lead">
              在浏览器里实时精修肤质与五官，或者用一句自然语言换背景、换穿搭。每次修改都会保留版本，随时拖动分割线逐像素对照。
            </p>
          </div>

          <div
            id="viewfinder-drop-area"
            className="viewfinder-drop"
            role="button"
            tabIndex={0}
            aria-label="点击或拖拽照片到此处打开"
            onClick={() => inputRef.current?.click()}
            onKeyDown={(e) => {
              if (e.key === 'Enter' || e.key === ' ') {
                e.preventDefault();
                inputRef.current?.click();
              }
            }}
          >
            <span className="reticle reticle-tl" aria-hidden="true" />
            <span className="reticle reticle-tr" aria-hidden="true" />
            <span className="reticle reticle-bl" aria-hidden="true" />
            <span className="reticle reticle-br" aria-hidden="true" />

            <span className="viewfinder-icon">
              <IconUpload size={20} />
            </span>
            <p className="viewfinder-title">{over ? '松开鼠标即可载入照片' : '拖入照片，或点击浏览文件'}</p>
            <p className="viewfinder-sub">
              支持 JPG / PNG / WebP，也可以直接 <span className="kbd">Ctrl / ⌘ + V</span> 粘贴剪贴板照片
            </p>
            <button
              id="btn-choose-photo"
              type="button"
              className="btn-primary viewfinder-cta"
              onClick={(e) => {
                e.stopPropagation();
                inputRef.current?.click();
              }}
            >
              选择本地照片
            </button>
            <input
              ref={inputRef}
              id="input-photo-initial"
              type="file"
              accept="image/jpeg,image/png,image/webp"
              hidden
              onChange={(e) => {
                const file = e.target.files?.[0];
                if (file) onFile(file);
                e.target.value = '';
              }}
            />
          </div>

          {error && (
            <div className="status-card status-card-bad" role="alert">
              <IconAlert size={16} />
              <div className="status-card-body">
                <p>{error}</p>
              </div>
            </div>
          )}

          <div className="intake-specs">
            <div className="spec-row">
              <IconShield size={16} />
              <span>
                <strong>本地美颜不出浏览器</strong> — 468 点人脸识别与 WebGL 双边滤波磨皮均在本地运行，照片不上传服务器。
              </span>
            </div>
            <div className="spec-row">
              <IconFaceScan size={16} />
              <span>
                <strong>一句话改图 + 五官锁定</strong> — 仅在点击「开始改图」时发给后端引擎；开启锁定五官可在换景换装后保留原本面容。
              </span>
            </div>
          </div>
        </section>
      </div>
    </main>
  );
}
