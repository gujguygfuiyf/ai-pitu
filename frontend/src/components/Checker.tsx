// The 24 patches of a photographic colour checker, in chart order.
const PATCHES = [
  '#735244', '#c29682', '#627a9d', '#576c43', '#8580b1', '#67bdaa',
  '#d67e2c', '#505ba6', '#c15a63', '#5e3c6c', '#9dbc40', '#e0a32e',
  '#383d96', '#469449', '#af363c', '#e7c71f', '#bb5695', '#0885a1',
  '#f3f3f2', '#c8c8c8', '#a0a0a0', '#7a7a79', '#555555', '#343434',
];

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

/** Brand mark: the first six Macbeth ColorChecker patches. */
export function CheckerMark() {
  return (
    <span className="mark" aria-hidden="true">
      {PATCHES.slice(0, 6).map((color) => (
        <span key={color} style={{ backgroundColor: color }} />
      ))}
    </span>
  );
}
