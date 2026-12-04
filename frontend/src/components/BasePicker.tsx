import { useEffect, useRef, useState } from 'react';
import { IconWand } from './Icons';

export type BaseOption = { id: string; label: string; note?: string; thumb: string };

type Props = {
  /** Every saved version, oldest first. */
  options: BaseOption[];
  /** Preselected: the version on screen. */
  initialId: string;
  prompt: string;
  onConfirm: (id: string) => void;
  onCancel: () => void;
};

/** Asks which saved version the next edit should start from. */
export function BasePicker({ options, initialId, prompt, onConfirm, onCancel }: Props) {
  const dialogRef = useRef<HTMLDialogElement>(null);
  const [chosen, setChosen] = useState(initialId);
  const latestId = options[options.length - 1]?.id;

  useEffect(() => {
    const dialog = dialogRef.current;
    if (dialog && !dialog.open) dialog.showModal();
  }, []);

  return (
    <dialog
      ref={dialogRef}
      className="base-picker"
      aria-labelledby="base-picker-title"
      onCancel={(e) => {
        e.preventDefault();
        onCancel();
      }}
    >
      <form
        method="dialog"
        onSubmit={(e) => {
          e.preventDefault();
          onConfirm(chosen);
        }}
      >
        <h2 id="base-picker-title">基于哪一张改？</h2>
        <p className="base-picker-prompt">“{prompt}”</p>
        <div className="base-picker-grid" role="radiogroup" aria-label="选择底图">
          {options.map((o, idx) => {
            const tags = [idx === 0 && '原始照片', o.id === latestId && idx > 0 && '最新', o.id === initialId && '正在看']
              .filter(Boolean)
              .join(' · ');
            return (
              <label key={o.id} className={`base-option${chosen === o.id ? ' is-chosen' : ''}`}>
                <input
                  type="radio"
                  name="base"
                  value={o.id}
                  checked={chosen === o.id}
                  onChange={() => setChosen(o.id)}
                />
                <span className="base-thumb">
                  <img src={o.thumb} alt="" />
                  <span className="history-idx">{String(idx + 1).padStart(2, '0')}</span>
                </span>
                <span className="base-label">{o.label}</span>
                <span className="base-note" title={o.note}>
                  {tags || o.note || ' '}
                </span>
              </label>
            );
          })}
        </div>
        <div className="base-picker-actions">
          <button type="button" className="btn-ghost" onClick={onCancel}>
            取消
          </button>
          <button type="submit" className="btn-primary" autoFocus>
            <IconWand size={14} />
            <span>用第 {options.findIndex((o) => o.id === chosen) + 1} 张开始改图</span>
          </button>
        </div>
      </form>
    </dialog>
  );
}
