// The 24 patches of a photographic colour checker, in chart order (warm archival calibration).
const PATCHES = [
  '#735244', '#C29682', '#627A9D', '#5A6E58', '#8580B1', '#67BDAA',
  '#AF5835', '#505BA6', '#C15A63', '#5E3C6C', '#9DBC40', '#C9963B',
  '#383D96', '#4E8251', '#9E3E36', '#D8BA3A', '#B25C86', '#397F8F',
  '#FAF6F0', '#DDD4C6', '#B7ADA0', '#8A7D70', '#5B5046', '#2B241E',
];

const MARK_PATCHES = ['#735244', '#C29682', '#AF5835', '#5A6E58', '#9A6B26', '#E5D9C7'];

/** Progress shown as a calibrated 24-patch colour checker lighting up patch by patch. */
export function CheckerProgress({ progress, label }: { progress: number; label: string }) {
  const clamped = Math.min(1, Math.max(0, progress));
  const lit = Math.max(1, Math.round(clamped * PATCHES.length));
  return (
    <div
      className="checker"
      role="progressbar"
      aria-label={label}
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={Math.round(clamped * 100)}
    >
      {PATCHES.map((color, i) => {
        const isLit = i < lit;
        const isLeading = i === lit - 1 && clamped < 1;
        return (
          <span
            key={i}
            className={`checker-patch${isLit ? ' is-lit' : ''}${isLeading ? ' is-leading' : ''}`}
            style={isLit ? { backgroundColor: color } : undefined}
          />
        );
      })}
    </div>
  );
}

/** Brand mark: six warm-toned archival swatch patches set in roasted espresso ink. */
export function CheckerMark() {
  return (
    <span className="mark" aria-hidden="true">
      {MARK_PATCHES.map((color) => (
        <span key={color} style={{ backgroundColor: color }} />
      ))}
    </span>
  );
}
