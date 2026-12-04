import { useEffect, useRef } from 'react';
import { IconRedo, IconUndo } from './Icons';

export type HistoryItem = { id: string; label: string; note?: string; thumb: string };

type Props = {
  items: HistoryItem[];
  currentId: string | null;
  onSelect: (id: string) => void;
  canUndo?: boolean;
  canRedo?: boolean;
  onUndo?: () => void;
  onRedo?: () => void;
};

/** Contact-sheet filmstrip showing every saved state; click any frame to jump back. */
export function HistoryStrip({
  items,
  currentId,
  onSelect,
  canUndo = false,
  canRedo = false,
  onUndo,
  onRedo,
}: Props) {
  const activeRef = useRef<HTMLButtonElement | null>(null);

  useEffect(() => {
    activeRef.current?.scrollIntoView({ behavior: 'smooth', block: 'nearest', inline: 'nearest' });
  }, [currentId, items.length]);

  return (
    <nav id="history-strip" className="history" aria-label="编辑版本记录">
      <div className="history-meta">
        <span className="history-title">版本胶片</span>
        <span className="history-count">{String(items.length).padStart(2, '0')} 帧</span>
        {items.length > 1 && onUndo && onRedo && (
          <div className="history-mobile-nav" role="group" aria-label="移动端版本切换">
            <button
              type="button"
              className="btn-ghost"
              disabled={!canUndo}
              aria-label="上一版本"
              onClick={onUndo}
            >
              <IconUndo size={13} />
            </button>
            <button
              type="button"
              className="btn-ghost"
              disabled={!canRedo}
              aria-label="下一版本"
              onClick={onRedo}
            >
              <IconRedo size={13} />
            </button>
          </div>
        )}
      </div>
      <div className="history-scroll">
        <ol>
          {items.map((item, idx) => {
            const isCurrent = item.id === currentId;
            return (
              <li key={item.id}>
                <button
                  ref={isCurrent ? activeRef : undefined}
                  id={`history-frame-${item.id}`}
                  type="button"
                  className="history-item"
                  aria-current={isCurrent ? 'true' : undefined}
                  title={item.note ? `${item.label}：${item.note}` : item.label}
                  onClick={() => onSelect(item.id)}
                >
                  <span className="history-thumb-wrap">
                    <img src={item.thumb} alt="" />
                    <span className="history-idx">{String(idx + 1).padStart(2, '0')}</span>
                  </span>
                  <span className="history-info">
                    <span className="history-label">{item.label}</span>
                    {item.note ? (
                      <span className="history-note">{item.note}</span>
                    ) : (
                      <span className="history-note">{idx === 0 ? '原始底片' : '本地保存'}</span>
                    )}
                  </span>
                </button>
              </li>
            );
          })}
        </ol>
      </div>
    </nav>
  );
}
