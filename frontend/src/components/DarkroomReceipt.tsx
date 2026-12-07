import { useEffect, useRef, useState } from 'react';
import { SLIDERS, isZero, type BeautyParams } from '../lib/beauty/params';
import { IconCheck, IconClose, IconCopy, IconStamp } from './Icons';

export type ReceiptEntry = {
  id: string;
  index: number;
  label: string;
  detail: string;
  meta?: string;
  active: boolean;
};

type Props = {
  open: boolean;
  onClose: () => void;
  ticketNo: string;
  width: number;
  height: number;
  faceCount: number | null;
  liveParams: BeautyParams;
  entries: ReceiptEntry[];
  onCopySuccess: () => void;
};

const BARCODE_WEIGHTS = [2, 1, 3, 1, 1, 2, 1, 3, 2, 1, 1, 2, 3, 1, 2, 1, 1, 3, 1, 2, 1, 2, 1, 3, 1, 2, 2, 1];

/**
 * Signature warm-paper interaction: pull-out darkroom recipe thermal ticket
 * with serrated sawtooth bottom edge, itemized beauty/AI edits, CSS barcode,
 * and a tactile terracotta wax/ink seal stamp.
 */
export function DarkroomReceipt({
  open,
  onClose,
  ticketNo,
  width,
  height,
  faceCount,
  liveParams,
  entries,
  onCopySuccess,
}: Props) {
  const wrapRef = useRef<HTMLDivElement>(null);
  const [stamped, setStamped] = useState(false);
  const [stampAngle, setStampAngle] = useState(-9);
  const [copied, setCopied] = useState(false);

  useEffect(() => {
    if (!open) return;
    const onPointerDown = (e: MouseEvent) => {
      const target = e.target as HTMLElement;
      if (target.closest('#btn-receipt-toggle')) return;
      if (wrapRef.current && !wrapRef.current.contains(target)) onClose();
    };
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    document.addEventListener('mousedown', onPointerDown);
    document.addEventListener('keydown', onKeyDown);
    return () => {
      document.removeEventListener('mousedown', onPointerDown);
      document.removeEventListener('keydown', onKeyDown);
    };
  }, [open, onClose]);

  if (!open) return null;

  const activeSliders = SLIDERS.filter(({ key }) => liveParams[key] > 0);
  const dateText = new Date().toLocaleDateString('zh-CN', {
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
  });

  const handleStamp = () => {
    if (!stamped) {
      const angles = [-12, -8, -5, 6, 9];
      setStampAngle(angles[Math.floor(Math.random() * angles.length)]);
      setStamped(true);
    } else {
      setStamped(false);
    }
  };

  const handleCopy = async () => {
    const lines = [
      `AI PITU ATELIER · 暗房修图工单 #${ticketNo}`,
      `日期: ${dateText}  |  尺寸: ${width} x ${height} px`,
      faceCount !== null ? `人脸识别: ${faceCount} 张 (468 pts)` : '人脸识别: 待检测',
      '--------------------------------',
      ...entries.map(
        (e) =>
          `${String(e.index).padStart(2, '0')} [${e.label}]${e.active ? ' *' : ''}  ${e.detail}${e.meta ? ` (${e.meta})` : ''}`,
      ),
    ];
    if (!isZero(liveParams)) {
      lines.push('--------------------------------');
      lines.push(
        '未保存美颜预览: ' + activeSliders.map(({ key, label }) => `${label} ${liveParams[key]}`).join(' / '),
      );
    }
    lines.push('--------------------------------');
    lines.push('慢一点，把真实留给光线。');
    try {
      await navigator.clipboard.writeText(lines.join('\n'));
      setCopied(true);
      onCopySuccess();
      setTimeout(() => setCopied(false), 1800);
    } catch {
      // Clipboard unavailable in restricted iframe contexts
    }
  };

  return (
    <div ref={wrapRef} id="darkroom-receipt-drawer" className="receipt-anchor" role="dialog" aria-label="暗房修图小票">
      <div className="receipt-slot" aria-hidden="true">
        <span className="receipt-slot-lip" />
      </div>

      <div className="receipt-shell">
        <div className="receipt-paper">
          <div className="receipt-head">
            <div>
              <p className="receipt-brand">AI PITU ATELIER</p>
              <p className="receipt-sub">暗房冲印工单 · NO.{ticketNo}</p>
            </div>
            <button
              id="btn-receipt-close"
              type="button"
              className="receipt-close"
              aria-label="收起修图小票"
              onClick={(e) => {
                e.stopPropagation();
                onClose();
              }}
            >
              <IconClose size={14} />
            </button>
          </div>

          <hr className="receipt-rule" />

          <dl className="receipt-kv">
            <div>
              <dt>DATE</dt>
              <dd>{dateText}</dd>
            </div>
            <div>
              <dt>FRAME</dt>
              <dd>
                {width} × {height} PX
              </dd>
            </div>
            <div>
              <dt>LANDMARKS</dt>
              <dd>{faceCount === null ? 'PENDING' : `${faceCount} FACE · 468 PT`}</dd>
            </div>
          </dl>

          <hr className="receipt-rule" />

          <div className="receipt-scroll">
            <p className="receipt-section-tag">VERSIONS · 版本记录 ({entries.length})</p>
            <ol className="receipt-items">
              {entries.map((entry) => (
                <li key={entry.id} className={entry.active ? 'is-active' : undefined}>
                  <div className="receipt-item-top">
                    <span className="receipt-item-idx">{String(entry.index).padStart(2, '0')}</span>
                    <span className="receipt-item-label">{entry.label}</span>
                    {entry.active && <span className="receipt-item-now">当前</span>}
                  </div>
                  <p className="receipt-item-detail">{entry.detail}</p>
                  {entry.meta && <p className="receipt-item-meta">{entry.meta}</p>}
                </li>
              ))}
            </ol>

            {activeSliders.length > 0 && (
              <>
                <hr className="receipt-rule" />
                <p className="receipt-section-tag">LIVE PREVIEW · 待应用美颜</p>
                <ul className="receipt-sliders">
                  {activeSliders.map(({ key, label }) => (
                    <li key={key}>
                      <span>{label}</span>
                      <span className="receipt-dots" aria-hidden="true" />
                      <span className="receipt-num">{liveParams[key]}</span>
                    </li>
                  ))}
                </ul>
              </>
            )}
          </div>

          <hr className="receipt-rule" />

          <div className="receipt-stamp-zone" onClick={handleStamp} role="presentation">
            <div className="receipt-barcode-block">
              <div className="receipt-barcode" aria-hidden="true">
                {BARCODE_WEIGHTS.slice(0, 22).map((w, i) => (
                  <span key={i} style={{ width: `${w * 1.8}px` }} />
                ))}
              </div>
              <p className="receipt-signoff">慢一点，把真实留给光线。</p>
            </div>

            {stamped ? (
              <div
                className="receipt-seal"
                style={{ '--stamp-rot': `${stampAngle}deg` } as React.CSSProperties}
                aria-label="已盖审片留档印章"
              >
                <svg viewBox="0 0 112 112" width="76" height="76" aria-hidden="true">
                  <circle cx="56" cy="56" r="50" fill="#FAF6F0" fillOpacity="0.92" stroke="currentColor" strokeWidth="2.6" />
                  <circle
                    cx="56"
                    cy="56"
                    r="42"
                    fill="none"
                    stroke="currentColor"
                    strokeWidth="1"
                    strokeDasharray="3 3"
                  />
                  <text x="56" y="44" textAnchor="middle" fontSize="10.5" letterSpacing="2" fill="currentColor">
                    ATELIER
                  </text>
                  <text x="56" y="63" textAnchor="middle" fontSize="15" fontWeight="600" fill="currentColor">
                    修片留档
                  </text>
                  <text x="56" y="78" textAnchor="middle" fontSize="8.5" letterSpacing="1.6" fill="currentColor">
                    APPROVED
                  </text>
                </svg>
              </div>
            ) : (
              <span className="receipt-seal-slot" aria-hidden="true">
                STAMP
              </span>
            )}
          </div>

          <div className="receipt-actions">
            <button id="btn-receipt-stamp" type="button" className="receipt-btn" onClick={handleStamp}>
              <IconStamp size={13} />
              <span>{stamped ? '揭去印章' : '盖章留档'}</span>
            </button>
            <button
              id="btn-receipt-copy"
              type="button"
              className="receipt-btn is-primary"
              onClick={() => void handleCopy()}
            >
              {copied ? <IconCheck size={13} /> : <IconCopy size={13} />}
              <span>{copied ? '已复制' : '复制配方'}</span>
            </button>
          </div>
        </div>

        {/* True serrated sawtooth paper tear edge sitting cleanly outside scroll bounds */}
        <svg className="receipt-tear" viewBox="0 0 300 12" preserveAspectRatio="none" aria-hidden="true">
          <polygon
            fill="currentColor"
            points="0,0 300,0 300,2 292.5,11 285,2 277.5,11 270,2 262.5,11 255,2 247.5,11 240,2 232.5,11 225,2 217.5,11 210,2 202.5,11 195,2 187.5,11 180,2 172.5,11 165,2 157.5,11 150,2 142.5,11 135,2 127.5,11 120,2 112.5,11 105,2 97.5,11 90,2 82.5,11 75,2 67.5,11 60,2 52.5,11 45,2 37.5,11 30,2 22.5,11 15,2 7.5,11 0,2"
          />
        </svg>
      </div>
    </div>
  );
}
