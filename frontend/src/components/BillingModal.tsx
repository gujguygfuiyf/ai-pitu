import { useCallback, useEffect, useRef, useState } from 'react';
import {
  createPayOrder,
  getPayOrderStatus,
  restoreBillingAccount,
  submitAlipayPostForm,
  type BillingState,
  type OrderStatusResponse,
  type PayOrder,
} from '../lib/api';
import {
  IconAlert,
  IconCheck,
  IconChevronDown,
  IconClose,
  IconCopy,
  IconLoader,
  IconRefresh,
  IconWallet,
} from './Icons';

type Props = {
  open: boolean;
  billing: BillingState | null;
  /** Out trade no returned from Alipay return_url (triggers active server polling & reconcile). */
  watchOrderNo: string | null;
  reason?: string | null;
  onClose: () => void;
  onClearWatchOrder: () => void;
  onRefreshBilling: () => Promise<BillingState | null>;
  onNotify: (text: string, kind?: 'ok' | 'error') => void;
};

const MAX_AUTO_POLLS = 30; // ~60s automatic polling when returning from Alipay

function formatTime(unixSec: number): string {
  const d = new Date(unixSec * 1000);
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

function orderStatusLabel(status: PayOrder['status']): string {
  if (status === 'paid') return '已到账';
  if (status === 'closed') return '已关闭';
  if (status === 'failed') return '未完成';
  return '待核实';
}

export function BillingModal({
  open,
  billing,
  watchOrderNo,
  reason,
  onClose,
  onClearWatchOrder,
  onRefreshBilling,
  onNotify,
}: Props) {
  const dialogRef = useRef<HTMLDialogElement>(null);
  const [selectedPackId, setSelectedPackId] = useState<string>('pack_1');
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [watchRes, setWatchRes] = useState<OrderStatusResponse | null>(null);
  const [polling, setPolling] = useState(false);
  const [pollCount, setPollCount] = useState(0);
  const [checkingOrderId, setCheckingOrderId] = useState<string | null>(null);
  const [restoreOpen, setRestoreOpen] = useState(false);
  const [restoreInput, setRestoreInput] = useState('');
  const [restoring, setRestoring] = useState(false);

  const packs = billing?.packs ?? [];
  const selectedPack = packs.find((p) => p.id === selectedPackId) ?? packs[0] ?? null;

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;
    if (open && !dialog.open) dialog.showModal();
    else if (!open && dialog.open) dialog.close();
  }, [open]);

  useEffect(() => {
    if (!open) return;
    setError(null);
    void onRefreshBilling();
  }, [open, onRefreshBilling]);

  const checkOrderOnce = useCallback(
    async (outTradeNo: string, isAuto = false) => {
      try {
        const res = await getPayOrderStatus(outTradeNo, true);
        setWatchRes(res);
        if (res.order.status === 'paid') {
          setPolling(false);
          await onRefreshBilling();
          if (!isAuto) onNotify(`订单已核实，到账 +${res.order.credits} 次`, 'ok');
        } else if (res.order.status === 'closed' || res.order.status === 'failed') {
          setPolling(false);
          await onRefreshBilling();
        }
        return res;
      } catch (err) {
        if (!isAuto) {
          onNotify(err instanceof Error ? err.message : '查单失败，请稍后重试', 'error');
        }
        return null;
      }
    },
    [onRefreshBilling, onNotify],
  );

  // Actively poll & reconcile via `alipay.trade.query` whenever returning from Alipay `return_url`.
  useEffect(() => {
    if (!open || !watchOrderNo) {
      setWatchRes(null);
      setPolling(false);
      setPollCount(0);
      return;
    }
    let cancelled = false;
    let timer: number | undefined;
    let attempt = 0;
    setPolling(true);
    setPollCount(0);

    const run = async () => {
      if (cancelled) return;
      attempt += 1;
      setPollCount(attempt);
      const res = await checkOrderOnce(watchOrderNo, true);
      if (cancelled) return;
      if (res && (res.order.status === 'paid' || res.order.status === 'closed' || res.order.status === 'failed')) {
        setPolling(false);
        return;
      }
      if (attempt < MAX_AUTO_POLLS) {
        timer = window.setTimeout(() => void run(), 2000);
      } else {
        setPolling(false);
      }
    };
    void run();

    return () => {
      cancelled = true;
      if (timer !== undefined) window.clearTimeout(timer);
    };
  }, [open, watchOrderNo, checkOrderOnce]);

  if (!open) return null;

  const copyText = async (value: string, label: string) => {
    try {
      await navigator.clipboard.writeText(value);
      onNotify(`已复制${label}`, 'ok');
    } catch {
      onNotify(`复制失败，请手动选中复制${label}`, 'error');
    }
  };

  const startAlipayCheckout = async () => {
    if (!selectedPack || submitting) return;
    setSubmitting(true);
    setError(null);
    try {
      const created = await createPayOrder(selectedPack.id);
      submitAlipayPostForm(created.form);
    } catch (err) {
      setError(err instanceof Error ? err.message : '创建订单失败，请稍后重试');
      setSubmitting(false);
    }
  };

  const handleManualReconcile = async (outTradeNo: string) => {
    setCheckingOrderId(outTradeNo);
    try {
      const res = await getPayOrderStatus(outTradeNo, true);
      await onRefreshBilling();
      if (res.order.status === 'paid') {
        onNotify(`补单成功！已到账 +${res.order.credits} 次`, 'ok');
      } else if (res.order.status === 'closed') {
        onNotify('该笔订单已关闭，未扣款', 'ok');
      } else {
        onNotify(res.query_detail || '支付宝暂未确认付款，完成支付后请再点一次', 'ok');
      }
    } catch (err) {
      onNotify(err instanceof Error ? err.message : '查单失败', 'error');
    } finally {
      setCheckingOrderId(null);
    }
  };

  const handleRestore = async () => {
    const code = restoreInput.trim();
    if (!code || restoring) return;
    setRestoring(true);
    setError(null);
    try {
      const res = await restoreBillingAccount(code);
      await onRefreshBilling();
      setRestoreInput('');
      setRestoreOpen(false);
      onNotify(`已找回额度：当前剩余 ${res.credits} 次`, 'ok');
    } catch (err) {
      setError(err instanceof Error ? err.message : '找回失败');
    } finally {
      setRestoring(false);
    }
  };

  const watchedOrder = watchRes?.order ?? null;
  const recentOrders = billing?.orders ?? [];

  return (
    <dialog
      ref={dialogRef}
      id="billing-modal"
      className="billing-modal"
      aria-labelledby="billing-modal-title"
      onCancel={(e) => {
        e.preventDefault();
        onClose();
      }}
      onClick={(e) => {
        if (e.target === dialogRef.current) onClose();
      }}
    >
      <div className="billing-sheet">
        <div className="billing-head">
          <div>
            <span className="base-picker-eyebrow">
              DARKROOM CREDITS · {billing?.sandbox ? 'ALIPAY SANDBOX' : 'ALIPAY WEB PAY'}
            </span>
            <h2 id="billing-modal-title">AI 改图次数包</h2>
          </div>
          <div className="billing-head-right">
            <span className="billing-balance-tag">
              <IconWallet size={13} />
              <span>剩余 {billing?.credits ?? 0} 次</span>
            </span>
            <button
              id="btn-billing-close"
              type="button"
              className="btn-ghost billing-close-btn"
              aria-label="关闭充值弹窗"
              onClick={onClose}
            >
              <IconClose size={15} />
            </button>
          </div>
        </div>

        <div className="billing-scroll">
          {/* Active return_url verification & trade.query reconciliation banner */}
          {watchOrderNo && (
            <div
              className={`billing-watch${
                watchedOrder?.status === 'paid'
                  ? ' is-paid'
                  : watchedOrder?.status === 'closed'
                    ? ' is-closed'
                    : ' is-pending'
              }`}
              role="status"
              aria-live="polite"
            >
              {watchedOrder?.status === 'paid' ? (
                <>
                  <div className="billing-watch-head">
                    <span className="billing-watch-title">
                      <IconCheck size={15} />
                      <span>
                        支付已核实 · 已到账 +{watchedOrder.credits} 次（¥{watchedOrder.amount_yuan}）
                      </span>
                    </span>
                    <span className="billing-source-tag">
                      {watchedOrder.paid_source === 'notify' ? '异步通知验签' : '主动查单补单'}
                    </span>
                  </div>
                  <div className="billing-watch-meta">
                    <span>商户单号：{watchedOrder.out_trade_no}</span>
                    {watchedOrder.trade_no && (
                      <span className="billing-trade-row">
                        <span>支付宝交易号：{watchedOrder.trade_no}</span>
                        <button
                          type="button"
                          className="btn-link"
                          onClick={() => void copyText(watchedOrder.trade_no!, '支付宝交易号')}
                        >
                          <IconCopy size={12} />
                          <span>复制</span>
                        </button>
                      </span>
                    )}
                    {watchRes && !watchRes.owned && (
                      <span className="billing-watch-hint">
                        本次打开的浏览器缺少原会话 Cookie，额度已安全发放到下单浏览器；可在下方输入找回码同步。
                      </span>
                    )}
                  </div>
                  <div className="billing-watch-actions">
                    <button
                      type="button"
                      className="btn-primary"
                      onClick={() => {
                        onClearWatchOrder();
                        onClose();
                      }}
                    >
                      立即去改图
                    </button>
                  </div>
                </>
              ) : watchedOrder?.status === 'closed' ? (
                <div className="billing-watch-head">
                  <span className="billing-watch-title">
                    <IconAlert size={15} />
                    <span>订单 {watchOrderNo} 已关闭，未发生扣款</span>
                  </span>
                  <button type="button" className="btn-link" onClick={onClearWatchOrder}>
                    收起
                  </button>
                </div>
              ) : (
                <>
                  <div className="billing-watch-head">
                    <span className="billing-watch-title">
                      {polling ? <IconLoader size={15} /> : <IconAlert size={15} />}
                      <span>
                        {polling
                          ? `正在向支付宝核实订单（第 ${pollCount} 次）…`
                          : '暂未收到付款成功回执'}
                      </span>
                    </span>
                    <button
                      type="button"
                      className="btn-ghost billing-mini-btn"
                      onClick={() => void checkOrderOnce(watchOrderNo, false)}
                    >
                      <IconRefresh size={12} />
                      <span>手动查单</span>
                    </button>
                  </div>
                  <p className="billing-watch-hint">
                    单号 <code className="note-mono">{watchOrderNo}</code>
                    。页面跳转本身不发放额度，仅在支付宝异步通知验签通过或主动查单返回{' '}
                    <code className="note-mono">TRADE_SUCCESS</code> 后自动入账。
                    {watchRes?.query_detail ? `（${watchRes.query_detail}）` : ''}
                  </p>
                </>
              )}
            </div>
          )}

          {reason && !watchOrderNo && (
            <div className="base-picker-tip">
              <strong>需要改图次数</strong>
              {reason}
            </div>
          )}

          {billing?.sandbox && (
            <div className="sidenote sidenote-warn">
              <IconAlert size={15} />
              <div className="sidenote-body">
                <p>
                  <strong>当前为支付宝沙箱测试环境</strong> — 请使用支付宝沙箱买家账号完成付款测试。
                </p>
              </div>
            </div>
          )}

          {billing && !billing.alipay_ready && (
            <div className="sidenote sidenote-warn" role="status">
              <IconAlert size={15} />
              <div className="sidenote-body">
                <p>
                  <strong>支付宝收款尚未就绪</strong> — {billing.alipay_detail}
                </p>
                <p>请在服务端 `.env.local` 或 `.env.production.local` 配置独立 APPID、RSA2 PKCS8 私钥与支付宝公钥。</p>
              </div>
            </div>
          )}

          {/* Server-hardcoded pricing table */}
          <div className="billing-section-copy">
            <span>本地 468 点人脸识别与 WebGL 实时美颜<strong>永久免费</strong></span>
            <span>云端 AI 改图每次消耗 1 次 · 失败自动退回</span>
          </div>

          <div className="pack-grid" role="radiogroup" aria-label="选择 AI 改图次数包">
            {packs.map((pack) => {
              const isSelected = selectedPack?.id === pack.id;
              return (
                <button
                  key={pack.id}
                  id={`pack-option-${pack.id}`}
                  type="button"
                  role="radio"
                  aria-checked={isSelected}
                  className={`pack-card${isSelected ? ' is-selected' : ''}`}
                  disabled={submitting}
                  onClick={() => setSelectedPackId(pack.id)}
                >
                  <span className="pack-card-top">
                    <span className="pack-name">{pack.name}</span>
                    {pack.badge && <span className="pack-badge">{pack.badge}</span>}
                  </span>
                  <span className="pack-price-row">
                    <span className="pack-currency">¥</span>
                    <span className="pack-price">{pack.amount_yuan}</span>
                    <span className="pack-credits">/ {pack.credits} 次</span>
                  </span>
                  <span className="pack-sub">{pack.subtitle}</span>
                </button>
              );
            })}
          </div>

          {error && (
            <div className="sidenote sidenote-bad" role="alert">
              <IconAlert size={15} />
              <div className="sidenote-body">
                <p>{error}</p>
              </div>
            </div>
          )}

          <div className="billing-cta-row">
            <button
              id="btn-alipay-checkout"
              type="button"
              className="btn-primary billing-pay-btn"
              disabled={!selectedPack || !billing?.alipay_ready || submitting}
              onClick={() => void startAlipayCheckout()}
            >
              {submitting ? <IconLoader size={15} /> : <IconWallet size={15} />}
              <span>
                {submitting
                  ? '正在前往支付宝…'
                  : selectedPack
                    ? `支付宝付款 ¥${selectedPack.amount_yuan}（${selectedPack.credits} 次）`
                    : '选择套餐'}
              </span>
            </button>
            <span className="billing-cta-note">
              电脑与手机浏览器均通过支付宝官方 <code className="note-mono">alipay.trade.page.pay</code> POST 跳转，服务端定价且单笔 ≤ ¥50。
            </span>
          </div>

          {/* Recent orders with trade_no copy + manual trade.query reconcile */}
          {recentOrders.length > 0 && (
            <div className="billing-orders">
              <div className="section-head">
                <span className="section-title">最近订单</span>
                <span className="section-mono">{recentOrders.length} 笔</span>
              </div>
              <ul className="order-list">
                {recentOrders.map((o) => (
                  <li key={o.out_trade_no} className="order-row">
                    <div className="order-row-main">
                      <span className="order-title">
                        {o.subject.replace(/^AI P图 Atelier -\s*/, '')} · ¥{o.amount_yuan}
                      </span>
                      <span className={`order-pill is-${o.status}`}>{orderStatusLabel(o.status)}</span>
                    </div>
                    <div className="order-row-sub">
                      <span>
                        {formatTime(o.created_at)} · {o.out_trade_no}
                      </span>
                      {o.status === 'pending' && billing?.alipay_ready && (
                        <button
                          type="button"
                          className="btn-link"
                          disabled={checkingOrderId === o.out_trade_no}
                          onClick={() => void handleManualReconcile(o.out_trade_no)}
                        >
                          {checkingOrderId === o.out_trade_no ? '查询中…' : '查单补单'}
                        </button>
                      )}
                      {o.status === 'paid' && o.trade_no && (
                        <button
                          type="button"
                          className="btn-link"
                          title={o.trade_no}
                          onClick={() => void copyText(o.trade_no!, '支付宝交易号')}
                        >
                          复制交易号
                        </button>
                      )}
                    </div>
                  </li>
                ))}
              </ul>
            </div>
          )}

          {/* Cross-browser durable recovery code */}
          {billing?.recovery_code && (
            <div className="advanced billing-recovery">
              <button
                type="button"
                className="advanced-toggle"
                aria-expanded={restoreOpen}
                onClick={() => setRestoreOpen((v) => !v)}
              >
                <span>额度找回码（换浏览器/清缓存不丢次数）</span>
                <IconChevronDown size={14} />
              </button>
              {restoreOpen && (
                <div className="advanced-body">
                  <div className="recovery-current">
                    <span>当前找回码</span>
                    <code className="recovery-code">{billing.recovery_code}</code>
                    <button
                      type="button"
                      className="btn-link"
                      onClick={() => void copyText(billing.recovery_code, '额度找回码')}
                    >
                      <IconCopy size={12} />
                      <span>复制</span>
                    </button>
                  </div>
                  <div className="field">
                    <label htmlFor="input-recovery-code">输入旧找回码恢复余额</label>
                    <div className="input-row">
                      <input
                        id="input-recovery-code"
                        className="input-text"
                        placeholder="例如：AP-XXXX-XXXX"
                        value={restoreInput}
                        onChange={(e) => setRestoreInput(e.target.value)}
                      />
                      <button
                        type="button"
                        disabled={!restoreInput.trim() || restoring}
                        onClick={() => void handleRestore()}
                      >
                        {restoring ? '恢复中…' : '恢复'}
                      </button>
                    </div>
                  </div>
                </div>
              )}
            </div>
          )}
        </div>
      </div>
    </dialog>
  );
}
