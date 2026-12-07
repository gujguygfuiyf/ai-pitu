import { useCallback, useRef, useState, type DragEvent, type KeyboardEvent, type PointerEvent } from 'react';
import { IconAlert, IconArrowRight, IconLock, IconSplitArrows, IconUpload } from './Icons';

export type SamplePortrait = {
  id: string;
  plate: string;
  label: string;
  note: string;
  src: string;
};

const SAMPLES: SamplePortrait[] = [
  {
    id: 'morning',
    plate: '01',
    label: '晨光陶室',
    note: '暖调胶片 · 适合肤质精修',
    src: '/samples/morning-portrait.jpg',
  },
  {
    id: 'studio',
    plate: '02',
    label: '窗边自然光',
    note: '中性灰墙 · 适合换背景测试',
    src: '/samples/studio-portrait.jpg',
  },
  {
    id: 'street',
    plate: '03',
    label: '街头午后',
    note: '户外散景 · 适合换装与加配饰',
    src: '/samples/street-portrait.jpg',
  },
];

type Props = {
  onFile: (file: Blob) => void;
  onSelectSample: (sample: SamplePortrait) => void;
  loadingSampleId: string | null;
  error: string | null;
};

/**
 * Warm-Paper Chapbook Light-Table Entry:
 * Open unbleached cotton paper, frameless archival print comparison,
 * hand-stitched divider, terracotta margin sidenote, 3-plate sample sheet,
 * and a calm colophon footer.
 */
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
      className={over ? 'entry-page is-over' : 'entry-page'}
      onDragOver={(e) => {
        e.preventDefault();
        setOver(true);
      }}
      onDragLeave={(e) => {
        if (e.currentTarget === e.target) setOver(false);
      }}
      onDrop={onDrop}
    >
      <div className="entry-container">
        {/* Hero Editorial Split */}
        <section className="entry-hero" aria-label="导入照片与效果对照">
          <figure className="plate-figure">
            <div className="plate-mat">
              <div
                ref={frameRef}
                id="showcase-compare"
                className="plate-frame"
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
                  className="plate-img"
                  src="/samples/studio-portrait.jpg"
                  alt="窗边自然光人像原片"
                  width={896}
                  height={1200}
                  draggable={false}
                />
                <img
                  className="plate-img"
                  src="/samples/studio-portrait-seaside.jpg"
                  alt="AI 一句话改图后的海边日落效果"
                  width={896}
                  height={1200}
                  style={{ clipPath: `inset(0 0 0 ${split * 100}%)` }}
                  draggable={false}
                />
                <div className="plate-divider" style={{ left: `${split * 100}%` }}>
                  <span className="plate-knob" aria-hidden="true">
                    <IconSplitArrows size={14} />
                  </span>
                </div>
                <span className="plate-tag plate-tag-left" style={{ opacity: split < 0.18 ? 0 : 1 }}>
                  原片
                </span>
                <span className="plate-tag plate-tag-right" style={{ opacity: split > 0.82 ? 0 : 1 }}>
                  改图后
                </span>
              </div>
            </div>
            <figcaption className="plate-caption">
              <span className="plate-fig-no">Fig. 01</span>
              <span className="plate-fig-text">「把背景换成海边日落，人物保持不变」</span>
              <span className="plate-fig-lock">
                <IconLock size={11} />
                锁定五官
              </span>
            </figcaption>
          </figure>

          <div className="intake-col">
            <p className="intake-eyebrow">No. 04 · Portrait Darkroom</p>
            <h1>放一张照片进来</h1>
            <p className="intake-lead">
              在浏览器里安静精修肤质与五官，或用一句话换去背景与衣着。每次改动都会留存为一帧胶片，随时拖动细线，与原片逐像素对照。
            </p>

            <div
              id="viewfinder-drop-area"
              className="linen-drop"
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
              <span className="stitch stitch-tl" aria-hidden="true" />
              <span className="stitch stitch-tr" aria-hidden="true" />
              <span className="stitch stitch-bl" aria-hidden="true" />
              <span className="stitch stitch-br" aria-hidden="true" />

              <span className="linen-drop-icon">
                <IconUpload size={19} />
              </span>
              <p className="linen-drop-title">{over ? '松开手指，放入这张底片' : '将人像拖入纸面，或浏览本地文件'}</p>
              <p className="linen-drop-sub">
                支持 JPG / PNG / WebP，亦可使用 <span className="kbd">Ctrl / ⌘ + V</span> 直接粘贴
              </p>
              <button
                id="btn-choose-photo"
                type="button"
                className="btn-primary linen-drop-cta"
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
              <div className="sidenote sidenote-bad" role="alert">
                <IconAlert size={15} />
                <div className="sidenote-body">
                  <p>{error}</p>
                </div>
              </div>
            )}

            <div className="ornament-rule" aria-hidden="true">
              <span />
              <em>✦</em>
              <span />
            </div>

            <aside className="sidenote" aria-label="隐私与工艺说明">
              <div className="sidenote-body">
                <p>
                  <strong>本地美颜不出浏览器</strong> — 468 点人脸识别与 WebGL 双边滤波磨皮均在本机完成，保留自然肌理，照片不上传服务器。
                </p>
                <p>
                  <strong>多模型一句话改图</strong> — 仅在点击「开始改图」时经服务端转发至 MiniMax 或 Google Gemini；开启锁定五官可对齐光线并贴回原貌。
                </p>
              </div>
            </aside>
          </div>
        </section>

        {/* Hand-stitched section divider */}
        <div className="section-ornament" aria-hidden="true">
          <span />
          <span>— 01 · 示例底片 —</span>
          <span />
        </div>

        {/* Unboxed 3-plate sample contact sheet sitting directly on open cotton paper */}
        <section className="samples-section" aria-label="示例人像底片">
          <div className="samples-head">
            <div>
              <h2>手边没有照片？先取一张底片试手</h2>
              <p className="samples-sub">点击任意一张示例人像，直接进入实时美颜与多模型改图工作台。</p>
            </div>
            <span className="samples-meta">3 PLATES · 896 × 1200</span>
          </div>

          <div className="samples-triad">
            {SAMPLES.map((sample) => {
              const loading = loadingSampleId === sample.id;
              return (
                <button
                  key={sample.id}
                  id={`sample-btn-${sample.id}`}
                  type="button"
                  className="sample-plate"
                  disabled={loadingSampleId !== null}
                  onClick={() => onSelectSample(sample)}
                >
                  <span className="sample-plate-photo">
                    <img src={sample.src} alt={`${sample.label}示例人像`} width={896} height={1200} />
                    <span className="sample-plate-no">{sample.plate}</span>
                  </span>
                  <span className="sample-plate-foot">
                    <span className="sample-plate-title">{sample.label}</span>
                    <span className="sample-plate-note">{sample.note}</span>
                    <span className="sample-plate-link">
                      <span>{loading ? '正在载入底片…' : '打开精修'}</span>
                      <IconArrowRight size={12} />
                    </span>
                  </span>
                </button>
              );
            })}
          </div>
        </section>

        {/* Warm-Paper Colophon Footer */}
        <footer className="colophon">
          <div className="colophon-left">
            <span className="colophon-mark">AI P图 Atelier</span>
            <span className="colophon-sep" aria-hidden="true">
              ·
            </span>
            <span>WebGL 实时精修 &amp; MiniMax / Google Gemini 改图</span>
          </div>
          <div className="colophon-right">
            <span className="colophon-type">Fraunces · Noto Serif SC · IBM Plex Mono</span>
            <span className="colophon-sep" aria-hidden="true">
              ·
            </span>
            <span className="colophon-quote">慢一点，把真实留给光线。</span>
          </div>
        </footer>
      </div>
    </main>
  );
}
