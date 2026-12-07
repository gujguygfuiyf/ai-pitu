import { useEffect, useRef, useState } from 'react';
import { IconWand } from './Icons';

export type BaseOption = { id: string; label: string; note?: string; thumb: string };

type Props = {
  /** Every saved version, oldest first; numbered 01, 02, ... like the filmstrip. */
  options: BaseOption[];
  /** Preselected: the version on screen. */
  initialId: string;
  prompt: string;
  /** How many other versions the engine can take as references (0 = none). */
  maxRefs: number;
  engineLabel: string;
  onConfirm: (baseId: string, refIds: string[], prompt: string) => void;
  onCancel: () => void;
};

const no = (idx: number) => String(idx + 1).padStart(2, '0');

/** Asks which version the next edit starts from, and which others go along as references. */
export function BasePicker({ options, initialId, prompt, maxRefs, engineLabel, onConfirm, onCancel }: Props) {
  const dialogRef = useRef<HTMLDialogElement>(null);
  const [baseId, setBaseId] = useState(initialId);
  const [refIds, setRefIds] = useState<string[]>([]);
  const [text, setText] = useState(prompt);
  const latestId = options[options.length - 1]?.id;
  const baseIdx = options.findIndex((o) => o.id === baseId);
  const firstRef = options.find((o) => o.id !== baseId);
  const example = firstRef
    ? `比如：「眼睛变形了，参考 ${no(options.indexOf(firstRef))} 把眼睛恢复，其他保持不变」`
    : '';

  useEffect(() => {
    const dialog = dialogRef.current;
    if (dialog && !dialog.open) dialog.showModal();
  }, []);

  const chooseBase = (id: string) => {
    setBaseId(id);
    setRefIds((ids) => ids.filter((r) => r !== id));
  };

  const toggleRef = (id: string) =>
    setRefIds((ids) => (ids.includes(id) ? ids.filter((r) => r !== id) : [...ids, id].slice(-maxRefs)));

  return (
    <dialog
      ref={dialogRef}
      className="base-picker"
      aria-labelledby="base-picker-title"
      onCancel={(e) => {
        e.preventDefault();
        onCancel();
      }}
      onClick={(e) => {
        if (e.target === dialogRef.current) onCancel();
      }}
    >
      <form
        method="dialog"
        onSubmit={(e) => {
          e.preventDefault();
          if (text.trim()) onConfirm(baseId, refIds, text.trim());
        }}
      >
        <div className="base-picker-head">
          <span className="base-picker-eyebrow">CONTACT SHEET · {options.length} FRAMES</span>
          <h2 id="base-picker-title">基于哪一张改？</h2>
        </div>

        <div className="base-picker-tip">
          {maxRefs > 0 ? (
            <>
              <strong>改得不满意？</strong>选改坏的那张作为“要改的”，再勾上原图或之前满意的版本作“参考”（最多 {maxRefs}{' '}
              张），然后在下面的指令里用版本编号写清哪里不好。{example}
            </>
          ) : (
            <>
              {engineLabel || '当前引擎'}只能基于一张图改。想勾选参考图、指出哪里改得不好，请切换到 MiniMax 或 Google
              Gemini。
            </>
          )}
        </div>

        <div className="base-picker-grid" role="radiogroup" aria-label="要改的照片">
          {options.map((o, idx) => {
            const isBase = o.id === baseId;
            const isRef = refIds.includes(o.id);
            const tags = [idx === 0 && '原始照片', o.id === latestId && idx > 0 && '最新', o.id === initialId && '正在看']
              .filter(Boolean)
              .join(' · ');
            const refsFull = refIds.length >= maxRefs && !isRef;
            return (
              <div key={o.id} className={`base-option${isBase ? ' is-chosen' : ''}${isRef ? ' is-ref' : ''}`}>
                <label className="base-pick">
                  <input type="radio" name="base" value={o.id} checked={isBase} onChange={() => chooseBase(o.id)} />
                  <span className="base-thumb">
                    <img src={o.thumb} alt="" />
                    <span className="history-idx">{no(idx)}</span>
                    {isBase && <span className="base-badge">要改的</span>}
                    {isRef && <span className="base-badge is-ref">参考</span>}
                  </span>
                  <span className="base-label">{o.label}</span>
                  <span className="base-note" title={o.note}>
                    {tags || o.note || ' '}
                  </span>
                </label>
                {maxRefs > 0 && !isBase && (
                  <label className="base-ref-toggle" title={refsFull ? `最多 ${maxRefs} 张参考图` : undefined}>
                    <input type="checkbox" checked={isRef} disabled={refsFull} onChange={() => toggleRef(o.id)} />
                    <span>作为参考</span>
                  </label>
                )}
              </div>
            );
          })}
        </div>

        {refIds.length > 5 && (
          <p className="base-picker-warn" role="status">
            已勾选 {refIds.length} 张参考图。参考的人物太多时，模型不一定每个人都能还原得像；只想修一处的话，勾最相关的一两张效果更好。
          </p>
        )}

        <label className="base-picker-prompt">
          <span>指令（可以在这里补充哪里不好）</span>
          <textarea value={text} rows={2} maxLength={500} onChange={(e) => setText(e.target.value)} />
        </label>

        <div className="base-picker-actions">
          <span className="base-picker-summary">
            改第 {no(baseIdx)} 张{refIds.length > 0 && `，参考 ${refIds.map((id) => no(options.findIndex((o) => o.id === id))).join('、')}`}
          </span>
          <button type="button" className="btn-ghost" onClick={onCancel}>
            取消
          </button>
          <button type="submit" className="btn-primary" disabled={!text.trim()} autoFocus>
            <IconWand size={14} />
            <span>开始改图</span>
          </button>
        </div>
      </form>
    </dialog>
  );
}
