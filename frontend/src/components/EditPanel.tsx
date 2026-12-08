import { useEffect, useState } from 'react';
import type { BillingState, EngineOption, Health, JobInfo, Suggestion, SuggestResult } from '../lib/api';
import { getApiBase, setApiBase } from '../lib/api';
import { CheckerProgress } from './Checker';
import { IconAlert, IconCheck, IconChevronDown, IconLock, IconSparkles, IconWallet, IconWand } from './Icons';

export type EditRequest = {
  prompt: string;
  seed?: number;
  lockFeatures: boolean;
  engine?: string;
  model?: string;
};

export type JobState =
  | { kind: 'idle' }
  | { kind: 'running'; job: JobInfo | null; startedAt: number }
  | { kind: 'error'; message: string }
  | { kind: 'done'; seed: number | null; note?: string; engineLabel?: string };

type Props = {
  health: Health | null;
  healthError: string | null;
  engines: EngineOption[];
  selectedEngine: EngineOption | null;
  selectedModel: string;
  onSelectEngine: (engineId: string) => void;
  onSelectModel: (model: string) => void;
  hasImage: boolean;
  /** Ideas for the current photo: null while they load (or with no photo). */
  ideas: SuggestResult | null;
  billing: BillingState | null;
  onOpenBilling: (reason?: string) => void;
  job: JobState;
  onSubmit: (request: EditRequest) => void;
  onCancel: () => void;
  onBackendChange: () => void;
};

// Background and outfit edits keep the face; edits to the face itself must not.
const SUGGESTIONS: Suggestion[] = [
  { text: '把背景换成海边日落，人物保持不变', lock: true },
  { text: '换成纯白色的证件照背景', lock: true },
  { text: '把衣服换成白衬衫', lock: true },
  { text: '去掉背景里的路人', lock: true },
  { text: '给人物戴上一副黑色墨镜', lock: false },
  { text: '改成水彩画风格', lock: false },
];

const ENGINE_SUBTITLE: Record<string, string> = {
  minimax: '自然肤质 · 极速出图',
  gemini: '人物一致 · 多场景编辑',
  dashscope: '中文指令 · Qwen 图像',
  fal: '开源模型 · 固定种子',
  comfyui: '本机显存 · 离线运行',
  diffusers: '服务器全精度推理',
  mock: '调试模拟引擎',
};

const MODEL_HINT: Record<string, string> = {
  'gemini-3-pro-image': 'Nano Banana Pro（画质最好，默认）',
  'gemini-3.1-flash-image': 'Nano Banana 2（更快、更便宜）',
  'gemini-3.1-flash-lite-image': 'Nano Banana 2 Lite（最便宜）',
  'MiniMax-H3-Image': 'MiniMax H3（标准画质）',
  'MiniMax-H3-Image-Highspeed': 'MiniMax H3 Highspeed（更快）',
};

export function formatJobStatus(job: JobInfo | null, startedAt: number, now = Date.now()): string {
  const seconds = Math.max(0, Math.round((now - startedAt) / 1000));
  if (!job) return `正在上传照片… ${seconds} 秒`;
  if (job.status === 'queued') {
    return job.position > 1 ? `排队中，前面还有 ${job.position - 1} 个任务` : `排队等待处理… ${seconds} 秒`;
  }
  return `${job.message || '正在冲洗画面'} · 已用 ${seconds} 秒`;
}

export function EditPanel({
  health,
  healthError,
  engines,
  selectedEngine,
  selectedModel,
  onSelectEngine,
  onSelectModel,
  hasImage,
  ideas,
  billing,
  onOpenBilling,
  job,
  onSubmit,
  onCancel,
  onBackendChange,
}: Props) {
  const [prompt, setPrompt] = useState('');
  const [lockFeatures, setLockFeatures] = useState(false);
  const [seedText, setSeedText] = useState('');
  const [backend, setBackend] = useState(getApiBase());
  const [advancedOpen, setAdvancedOpen] = useState(false);
  const [savedBackendHint, setSavedBackendHint] = useState(false);
  const [tickNow, setTickNow] = useState(() => Date.now());

  const running = job.kind === 'running';
  const activeReady = selectedEngine ? selectedEngine.ready : Boolean(health?.ready);
  const activeLabel = selectedEngine?.label ?? health?.label ?? '云端服务';
  const activeRemote = selectedEngine ? selectedEngine.remote : Boolean(health?.remote);
  const seedWorks = selectedEngine ? selectedEngine.supports_seed : health?.supports_seed !== false;
  const activeDetail = selectedEngine?.detail ?? health?.detail;
  const subModels = selectedEngine?.models && selectedEngine.models.length > 1 ? selectedEngine.models : [];

  const fromModel = ideas?.source === 'gemini';
  const chips = fromModel ? ideas.suggestions : SUGGESTIONS;
  const ideasLoading = hasImage && ideas === null;
  const billingEnabled = Boolean(billing?.enabled);
  const outOfCredits = billingEnabled && (billing?.credits ?? 0) <= 0;

  const canSubmit = hasImage && activeReady && !running && (outOfCredits || prompt.trim().length > 0);

  useEffect(() => {
    if (!running) return;
    setTickNow(Date.now());
    const id = setInterval(() => setTickNow(Date.now()), 1000);
    return () => clearInterval(id);
  }, [running]);

  const service = `${/^[A-Za-z0-9]/.test(activeLabel) ? ' ' : ''}${activeLabel}${/[A-Za-z0-9.]$/.test(activeLabel) ? ' ' : ''}`;

  const submit = () => {
    if (!canSubmit) return;
    if (outOfCredits) {
      onOpenBilling('一句话 AI 改图每次消耗 1 次（失败自动退回），请先通过支付宝购买次数包。');
      return;
    }
    const seed = seedText.trim() === '' || !seedWorks ? undefined : Number(seedText);
    onSubmit({
      prompt: prompt.trim(),
      seed: Number.isFinite(seed) ? seed : undefined,
      lockFeatures,
      engine: selectedEngine?.id,
      model: selectedModel || selectedEngine?.model,
    });
  };

  return (
    <div className="panel-body">
      {/* Hairline Model / Engine Selector */}
      {engines.length > 0 && (
        <div className="panel-section">
          <div className="section-head">
            <h2 className="section-title">改图模型</h2>
            <span className="section-mono">
              {engines.filter((e) => e.ready).length}/{engines.length} 就绪
            </span>
          </div>

          <div
            className={engines.length === 1 ? 'engine-grid is-single' : 'engine-grid'}
            role="radiogroup"
            aria-label="选择改图引擎"
          >
            {engines.map((eng) => {
              const isSelected = selectedEngine?.id === eng.id;
              return (
                <button
                  key={eng.id}
                  id={`engine-option-${eng.id}`}
                  type="button"
                  role="radio"
                  aria-checked={isSelected}
                  className={`engine-card${isSelected ? ' is-selected' : ''}${!eng.ready ? ' is-unready' : ''}`}
                  disabled={running}
                  title={eng.detail}
                  onClick={() => onSelectEngine(eng.id)}
                >
                  <span className="engine-card-head">
                    <span className="engine-card-name">{eng.label}</span>
                    <span
                      className={`engine-card-dot${eng.ready ? ' is-ok' : ' is-warn'}`}
                      aria-label={eng.ready ? '已就绪' : '未就绪'}
                    />
                  </span>
                  <span className="engine-card-sub">
                    {eng.ready ? ENGINE_SUBTITLE[eng.id] ?? eng.model : '等待配置 API Key'}
                  </span>
                </button>
              );
            })}
          </div>

          {subModels.length > 1 && (
            <div className="model-variant-row">
              <label htmlFor="select-model-variant" className="model-variant-label">
                模型版本
              </label>
              <div className="model-select-wrap">
                <select
                  id="select-model-variant"
                  className="model-select"
                  value={selectedModel || selectedEngine?.model || ''}
                  disabled={running}
                  onChange={(e) => onSelectModel(e.target.value)}
                >
                  {subModels.map((m) => (
                    <option key={m} value={m}>
                      {MODEL_HINT[m] ?? m}
                    </option>
                  ))}
                </select>
                <IconChevronDown size={14} className="model-select-arrow" />
              </div>
            </div>
          )}
        </div>
      )}

      {!activeReady && (
        <div className="sidenote sidenote-warn" role="status">
          <IconAlert size={15} />
          <div className="sidenote-body">
            <p>
              <strong>
                {healthError
                  ? '改图后端尚未连接'
                  : selectedEngine
                    ? `${selectedEngine.label} 尚未就绪`
                    : '改图后端正在准备'}
              </strong>
            </p>
            <p>{healthError ?? activeDetail}</p>
            {healthError && (
              <p>
                在 <code className="note-mono">backend</code> 目录运行 <code className="note-mono">python run.py</code>
                ，或在下方高级设置填写后端地址。
              </p>
            )}
            <p>
              <button id="btn-recheck-backend" type="button" className="btn-link" onClick={onBackendChange}>
                重新检测连接
              </button>
            </p>
          </div>
        </div>
      )}

      {/* Prompt Sheet Composer */}
      <div className="panel-section">
        <div className="section-head">
          <label className="section-title" htmlFor="prompt">
            改图手记
          </label>
          <span className="section-hint">用一句话描述画面变化</span>
        </div>
        <div className="composer-box">
          <textarea
            id="prompt"
            rows={3}
            maxLength={500}
            placeholder="例如：把背景换成傍晚的海边日落，暖色逆光，人物和衣服保持不变"
            value={prompt}
            disabled={running}
            onChange={(e) => setPrompt(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) submit();
            }}
          />
          <div className="composer-meta">
            <span className="composer-count">{prompt.length} / 500</span>
            {prompt.length > 0 && !running && (
              <button id="btn-clear-prompt" type="button" className="btn-link composer-clear" onClick={() => setPrompt('')}>
                清空
              </button>
            )}
          </div>
        </div>
      </div>

      {/* Kraft Bookmark Prompt Suggestions */}
      <div className="panel-section">
        <div className="section-head">
          <span className="section-title">{fromModel ? '为这张照片推荐' : '常用指令灵感'}</span>
          <span className="section-hint" aria-live="polite">
            {ideasLoading ? '正在看照片，生成推荐…' : '点选自动填入'}
          </span>
        </div>
        <div className="chips" role="group" aria-label="推荐指令" aria-busy={ideasLoading}>
          {chips.map((s, idx) => (
            <button
              key={s.text}
              id={`suggestion-chip-${idx}`}
              type="button"
              className="chip"
              aria-pressed={prompt === s.text}
              disabled={running}
              title={s.lock ? '将同时开启「锁定五官」' : '适合关闭「锁定五官」'}
              onClick={() => {
                setPrompt(s.text);
                setLockFeatures(s.lock);
              }}
            >
              {s.lock ? <IconLock size={11} /> : <IconSparkles size={11} />}
              <span>{s.text}</span>
            </button>
          ))}
        </div>
      </div>

      {/* Hairline Face Identity Lock Switch */}
      <label className={`switch-row${lockFeatures ? ' is-on' : ''}`} htmlFor="toggle-lock-features">
        <div className="switch-copy">
          <span className="switch-title">
            <IconLock size={13} />
            <span>锁定五官</span>
          </span>
          <span className="switch-desc">
            改完后自动对齐光线并羽化贴回原貌，适合换背景与换装；改发型、加眼镜或转画风时建议关闭。
          </span>
        </div>
        <span className="switch-control">
          <input
            id="toggle-lock-features"
            type="checkbox"
            role="switch"
            aria-checked={lockFeatures}
            checked={lockFeatures}
            disabled={running}
            onChange={(e) => setLockFeatures(e.target.checked)}
          />
          <span className="switch-track" aria-hidden="true">
            <span className="switch-thumb" />
          </span>
        </span>
      </label>

      {/* Primary Action */}
      <div className="edit-cta-wrap">
        {billingEnabled && (
          <div className={`edit-credit-bar${outOfCredits ? ' is-empty' : ''}`}>
            <span className="edit-credit-copy">
              <IconWallet size={13} />
              <span>
                改图余额 <strong>{billing?.credits ?? 0} 次</strong> · 每次扣 1 次（失败自动退）
              </span>
            </span>
            <button
              id="btn-edit-topup"
              type="button"
              className="btn-link"
              onClick={() => onOpenBilling()}
            >
              支付宝充值
            </button>
          </div>
        )}
        {running ? (
          <button id="btn-cancel-edit" type="button" className="btn-danger-soft edit-cta-btn" onClick={onCancel}>
            停止等待
          </button>
        ) : outOfCredits ? (
          <button
            id="btn-submit-edit"
            type="button"
            className="btn-primary edit-cta-btn"
            disabled={!hasImage || !activeReady}
            onClick={submit}
          >
            <IconWallet size={15} />
            <span>支付宝购买改图次数（¥0.99 起）</span>
          </button>
        ) : (
          <button
            id="btn-submit-edit"
            type="button"
            className="btn-primary edit-cta-btn"
            disabled={!canSubmit}
            onClick={submit}
          >
            <IconWand size={15} />
            <span>{activeReady ? `使用 ${activeLabel} 开始改图` : '开始改图'}</span>
          </button>
        )}
        <div className="edit-cta-meta">
          <span>
            {activeReady && activeRemote
              ? `照片将经服务端发给${service}处理`
              : activeReady
                ? `当前引擎：${activeLabel}`
                : '选择已就绪引擎或连接后端后可用'}
          </span>
          {!running && hasImage && activeReady && <span className="kbd">Ctrl/⌘ + Enter</span>}
        </div>
      </div>

      {/* Live Progress / Result / Error Feedback */}
      {job.kind === 'running' && (
        <div className="checker-card" aria-live="polite">
          <div className="checker-head">
            <span>冲洗进度</span>
            <span className="checker-pct">{Math.round((job.job?.progress ?? 0) * 100)}%</span>
          </div>
          <CheckerProgress progress={job.job?.progress ?? 0} label="改图进度" />
          <p className="note">{formatJobStatus(job.job, job.startedAt, tickNow)}</p>
        </div>
      )}

      {job.kind === 'error' && (
        <div className="sidenote sidenote-bad" role="alert">
          <IconAlert size={15} />
          <div className="sidenote-body">
            <p>
              <strong>改图未完成</strong> — {job.message}
            </p>
          </div>
        </div>
      )}

      {job.kind === 'done' && (
        <div className="sidenote sidenote-ok" role="status">
          <IconCheck size={15} />
          <div className="sidenote-body">
            <p>
              <strong>
                {job.engineLabel ? `${job.engineLabel} 改图完成，已收入底片栏与修图小票` : '改图完成，已收入底片栏'}
              </strong>
            </p>
            {job.note && <p>{job.note}</p>}
            {job.seed !== null && (
              <div className="seed-pill">
                <span>Seed: {job.seed}</span>
                {seedWorks && (
                  <button
                    id="btn-reuse-seed"
                    type="button"
                    className="btn-link"
                    onClick={() => {
                      setSeedText(String(job.seed));
                      setAdvancedOpen(true);
                    }}
                  >
                    填入复用
                  </button>
                )}
              </div>
            )}
          </div>
        </div>
      )}

      {/* Collapsible Advanced Settings */}
      <div className="advanced">
        <button
          id="btn-toggle-advanced"
          type="button"
          className="advanced-toggle"
          aria-expanded={advancedOpen}
          aria-controls="advanced-settings-body"
          onClick={() => setAdvancedOpen((v) => !v)}
        >
          <span>高级设置（随机种子 / 后端地址）</span>
          <IconChevronDown size={14} />
        </button>

        {advancedOpen && (
          <div id="advanced-settings-body" className="advanced-body">
            {seedWorks && (
              <div className="field">
                <label htmlFor="seed">随机种子（留空则每次随机）</label>
                <div className="input-row">
                  <input
                    id="seed"
                    className="input-text"
                    inputMode="numeric"
                    placeholder="例如：42"
                    value={seedText}
                    onChange={(e) => setSeedText(e.target.value.replace(/[^0-9]/g, ''))}
                  />
                  {seedText && (
                    <button type="button" onClick={() => setSeedText('')}>
                      随机
                    </button>
                  )}
                </div>
              </div>
            )}

            <div className="field">
              <label htmlFor="backend">后端地址（留空使用当前同源代理）</label>
              <div className="input-row">
                <input
                  id="backend"
                  className="input-text"
                  placeholder="http://127.0.0.1:8765"
                  value={backend}
                  onChange={(e) => {
                    setBackend(e.target.value);
                    setSavedBackendHint(false);
                  }}
                />
                <button
                  id="btn-save-backend"
                  type="button"
                  onClick={() => {
                    setApiBase(backend);
                    setSavedBackendHint(true);
                    onBackendChange();
                  }}
                >
                  保存
                </button>
              </div>
              {savedBackendHint && <p className="note">已保存地址并重新检测连接。</p>}
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
