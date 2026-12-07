import type { CSSProperties } from 'react';
import {
  PRESETS,
  SLIDERS,
  ZERO_PARAMS,
  isZero,
  sameParams,
  type BeautyKey,
  type BeautyParams,
} from '../lib/beauty/params';
import { IconAlert, IconCheck, IconFaceScan, IconLoader, IconReset } from './Icons';

export type FaceStatus =
  | { kind: 'idle' }
  | { kind: 'detecting' }
  | { kind: 'found'; count: number }
  | { kind: 'error'; message: string };

type Props = {
  params: BeautyParams;
  onChange: (params: BeautyParams) => void;
  onApply: () => void;
  faceStatus: FaceStatus;
  onRetryFaces: () => void;
  rendererError: string | null;
};

const NEEDS_FACE: BeautyKey[] = ['smooth', 'slim', 'eyes'];

const PRESET_DESC: Record<string, string> = {
  natural: '清透留肌理',
  refined: '柔和轮廓光',
};

function FaceSidenote({ status, onRetry }: { status: FaceStatus; onRetry: () => void }) {
  switch (status.kind) {
    case 'idle':
      return null;
    case 'detecting':
      return (
        <div className="sidenote" role="status">
          <IconLoader size={15} />
          <div className="sidenote-body">
            <p>
              <strong>正在识别人脸特征点…</strong> 首次需加载约 4 MB 的本地模型。
            </p>
          </div>
        </div>
      );
    case 'found':
      if (status.count === 0) {
        return (
          <div className="sidenote sidenote-warn" role="status">
            <IconAlert size={15} />
            <div className="sidenote-body">
              <p>
                <strong>未识别到清晰人脸</strong> — 磨皮、瘦脸与大眼暂不可用；美白、红润与清晰仍可调节。
              </p>
            </div>
          </div>
        );
      }
      return (
        <div className="sidenote sidenote-ok" role="status">
          <IconFaceScan size={15} />
          <div className="sidenote-body">
            <p>
              <strong>已识别 {status.count} 张人脸</strong> —{' '}
              {status.count > 2
                ? '468 点蒙版已对齐，瘦脸与大眼作用于最大的两张脸。'
                : '468 点皮肤蒙版已就绪，拖动滑杆实时对照。'}
            </p>
          </div>
        </div>
      );
    case 'error':
      return (
        <div className="sidenote sidenote-bad" role="alert">
          <IconAlert size={15} />
          <div className="sidenote-body">
            <p>
              <strong>人脸识别失败</strong> — {status.message}{' '}
              <button id="btn-retry-faces" type="button" className="btn-link" onClick={onRetry}>
                重新识别
              </button>
            </p>
          </div>
        </div>
      );
  }
}

export function BeautyPanel({ params, onChange, onApply, faceStatus, onRetryFaces, rendererError }: Props) {
  if (rendererError) {
    return (
      <div className="panel-body">
        <div className="sidenote sidenote-bad" role="alert">
          <IconAlert size={15} />
          <div className="sidenote-body">
            <p>
              <strong>WebGL 渲染器不可用</strong> — {rendererError}
            </p>
          </div>
        </div>
      </div>
    );
  }

  const noFace = faceStatus.kind === 'found' && faceStatus.count === 0;
  const faceUnknown = faceStatus.kind !== 'found';
  const modifiedCount = SLIDERS.filter(({ key }) => params[key] > 0).length;
  const zero = isZero(params);

  const setParam = (key: BeautyKey, value: number) => onChange({ ...params, [key]: value });

  const groups: { id: 'skin' | 'shape'; no: string; title: string }[] = [
    { id: 'skin', no: '01', title: '肤质与光感' },
    { id: 'shape', no: '02', title: '五官与轮廓' },
  ];

  return (
    <div className="panel-body">
      <FaceSidenote status={faceStatus} onRetry={onRetryFaces} />

      <div className="panel-section">
        <div className="section-head">
          <h2 className="section-title">配方预设</h2>
          {!zero && (
            <button
              id="btn-reset-presets"
              type="button"
              className="btn-link section-reset"
              onClick={() => onChange(ZERO_PARAMS)}
            >
              全部归零
            </button>
          )}
        </div>
        <div className="preset-grid" role="group" aria-label="美颜预设">
          <button
            id="preset-none"
            type="button"
            className="preset-btn"
            aria-pressed={zero}
            onClick={() => onChange(ZERO_PARAMS)}
          >
            <span className="preset-name">不美颜</span>
            <span className="preset-desc">原始直出</span>
          </button>
          {PRESETS.map((preset) => (
            <button
              key={preset.id}
              id={`preset-${preset.id}`}
              type="button"
              className="preset-btn"
              aria-pressed={sameParams(params, preset.params)}
              onClick={() => onChange(preset.params)}
            >
              <span className="preset-name">{preset.label}</span>
              <span className="preset-desc">{PRESET_DESC[preset.id] ?? '推荐参数'}</span>
            </button>
          ))}
        </div>
      </div>

      {groups.map((group) => (
        <fieldset key={group.id} className="slider-group">
          <legend>
            <span className="legend-no">{group.no}</span>
            <span>{group.title}</span>
          </legend>
          {SLIDERS.filter((s) => s.group === group.id).map(({ key, label }) => {
            const disabled = NEEDS_FACE.includes(key) && (noFace || faceUnknown);
            const value = params[key];
            const id = `slider-${key}`;
            return (
              <div
                key={key}
                className={`slider-row${disabled ? ' is-disabled' : ''}${value > 0 ? ' is-active' : ''}`}
              >
                <span className="slider-label-wrap">
                  <label htmlFor={id}>{label}</label>
                  {value > 0 && !disabled && (
                    <button
                      type="button"
                      className="slider-reset-dot"
                      aria-label={`重置${label}为 0`}
                      title={`点击重置${label}`}
                      onClick={() => setParam(key, 0)}
                    />
                  )}
                </span>
                <input
                  id={id}
                  type="range"
                  min={0}
                  max={100}
                  step={1}
                  value={value}
                  disabled={disabled}
                  title="拖动调节，双击归零"
                  onDoubleClick={() => !disabled && setParam(key, 0)}
                  onChange={(e) => setParam(key, Number(e.target.value))}
                  style={{ '--fill': `${value}%` } as CSSProperties}
                />
                <output className="slider-val" htmlFor={id}>
                  {value}
                </output>
              </div>
            );
          })}
        </fieldset>
      ))}

      <div className="panel-footer">
        <div className="footer-actions">
          <button
            id="btn-beauty-reset"
            type="button"
            disabled={zero}
            title="重置所有美颜滑杆"
            onClick={() => onChange(ZERO_PARAMS)}
          >
            <IconReset size={14} />
            <span>重置</span>
          </button>
          <button id="btn-beauty-apply" type="button" className="btn-primary" disabled={zero} onClick={onApply}>
            <IconCheck size={15} />
            <span>{modifiedCount > 0 ? `应用到照片（${modifiedCount} 项）` : '应用到照片'}</span>
          </button>
        </div>
        <p className="footer-note">美颜在浏览器本地实时演算，照片不上传；应用后自动记入暗房修图小票。</p>
      </div>
    </div>
  );
}
