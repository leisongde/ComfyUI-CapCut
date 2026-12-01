import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react'
import { UserRound, RefreshCw, LogOut, KeyRound, ExternalLink } from 'lucide-react'
import { toast } from 'sonner'
import QRCode from 'qrcode'
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogDescription } from '@/components/ui/dialog'
import { request } from './bridge'
import { clearMemberKey, setMemberKey } from './member-key'

type MemberState = {
  site_url: string
  logged_in: boolean
  requires_2fa: boolean
  user?: { id: string | number; email: string; username?: string; avatar_url?: string; balance?: number; created_at?: string; concurrency?: number; role?: string; total_recharged?: number } | null
  key_status: string
  key_masked: string
  key_error: string
  subscriptions: Array<{ id?: number; group_name?: string; group?: { name?: string }; status?: string; expires_at?: string }>
}
type AuthSettings = {
  registration_enabled?: boolean
  email_verify_enabled?: boolean
  invitation_code_enabled?: boolean
  promo_code_enabled?: boolean
  turnstile_enabled?: boolean
}

const memberRequest = <T,>(action: string, payload: unknown = {}) => request<T>(`capcut:member:${action}` as never, payload)
const keyStatusText: Record<string, string> = {
  bound: '已绑定 Plus，生成时直接使用', none: '等待同步 Plus 分组',
  no_group: '账号暂无 Plus 分组权限，请前往会员网站开通', error: '同步失败，可重新同步',
}
const dateLabel = (value?: string) => value ? new Date(value).toLocaleString('zh-CN', { dateStyle: 'long', timeStyle: 'short' }) : '—'
const money = (value?: number, currency = 'CNY', digits = 2) => value == null ? '—' : new Intl.NumberFormat('zh-CN', {
  style: 'currency', currency: /^[A-Z]{3}$/.test(currency) ? currency : 'CNY', maximumFractionDigits: digits,
}).format(value)

type PaymentKind = 'balance' | 'subscription'
type Checkout = {
  plans: Array<{ id: number; name: string; price: number; currency?: string; validity_days?: number; validity_unit?: string; description?: string }>
  balance_disabled: boolean
  methods: Record<string, { currency?: string; single_min?: number; single_max?: number }>
  global_min?: number
  global_max?: number
}
type PaymentOrder = {
  order_id: string
  status: string
  amount?: number
  pay_amount?: number
  currency?: string
  balance?: number
  total_recharged?: number
  order_type?: PaymentKind
  created_at?: string
  pay_url?: string
  qr_code?: string
  out_trade_no?: string
  expires_at?: string
}
type PaymentHistoryItem = Pick<PaymentOrder, 'status' | 'amount' | 'pay_amount' | 'currency' | 'order_type' | 'out_trade_no' | 'created_at'> & { id?: number }
type RechargeOrder = PaymentOrder & { method: string; account: string | number }

const avatarTypes = ['image/png', 'image/jpeg', 'image/webp', 'image/gif']
const paymentName = (method: string) => method.startsWith('wxpay') ? '微信支付' : '支付宝'
const paymentStatus: Record<string, string> = {
  pending: '待支付', paid: '已支付，等待到账', recharging: '正在到账', completed: '充值成功',
  cancelled: '已取消', canceled: '已取消', expired: '二维码已过期', failed: '订单失败', refunded: '已退款',
}
const closedOrders = ['completed', 'cancelled', 'canceled', 'expired', 'failed', 'refunded']

function MemberAvatar({ url, preview = false }: { url?: string; preview?: boolean }) {
  const [failed, setFailed] = useState('')
  return <div className={`member-avatar${preview ? ' member-avatar-preview' : ''}`}>
    {url && failed !== url ? <img src={url} alt="会员头像" onError={() => setFailed(url)} /> : <UserRound size={22} />}
  </div>
}

function PaymentQr({ order }: { order: RechargeOrder }) {
  const value = order.qr_code || order.pay_url || ''
  const [image, setImage] = useState('')
  const [failed, setFailed] = useState(false)
  const imageUrl = /^(data:image\/(png|jpeg|webp|gif);base64,|https?:\/\/[^\s?#]+\.(png|jpe?g|webp|gif)([?#]|$))/i.test(value)
  useEffect(() => {
    setImage(''); setFailed(false)
    if (!value || imageUrl) return
    let active = true
    void QRCode.toDataURL(value, { width: 240, margin: 3, errorCorrectionLevel: 'M' })
      .then((url: string) => { if (active) setImage(url) })
      .catch(() => { if (active) setFailed(true) })
    return () => { active = false }
  }, [value, imageUrl])

  const label = `${paymentName(order.method)}${order.order_type === 'subscription' ? '套餐支付' : '充值'}二维码`
  return <>
    {!failed && (imageUrl || image) && <div className="member-payment-qr">
      <img src={imageUrl ? value : image} alt={label} onError={() => setFailed(true)} />
      <small>用{paymentName(order.method)}扫码{order.qr_code ? '' : '打开支付页'}</small>
    </div>}
    {order.pay_url && <a href={order.pay_url} target="_blank" rel="noopener noreferrer">打开支付页面<ExternalLink size={14} /></a>}
    {(failed || !value) && !order.pay_url && <p className="member-error">该订单未提供可用的支付二维码，请在会员网站查看订单。</p>}
  </>
}

type MemberCenterProps = {
  open?: boolean
  onOpenChange?: (open: boolean) => void
  onAuthChange?: (loggedIn: boolean) => void
}

export function MemberCenter({ open: controlledOpen, onOpenChange, onAuthChange }: MemberCenterProps = {}) {
  const [internalOpen, setInternalOpen] = useState(false), [reload, setReload] = useState(0)
  const open = controlledOpen ?? internalOpen
  const setOpen = (value: boolean) => {
    if (controlledOpen === undefined) setInternalOpen(value)
    onOpenChange?.(value)
  }
  const [member, setMember] = useState<MemberState | null>(null)
  const [settings, setSettings] = useState<AuthSettings | null>(null)
  const [mode, setMode] = useState<'login' | 'register'>('login')
  const [busy, setBusy] = useState(false), [loading, setLoading] = useState(false)
  const [error, setError] = useState(''), [notice, setNotice] = useState('')
  const [email, setEmail] = useState(''), [password, setPassword] = useState(''), [confirmation, setConfirmation] = useState('')
  const [code, setCode] = useState(''), [invitation, setInvitation] = useState(''), [promo, setPromo] = useState('')
  const [countdown, setCountdown] = useState(0)
  const [nickname, setNickname] = useState('')
  const [avatarChange, setAvatarChange] = useState<string>()
  const avatarInput = useRef<HTMLInputElement>(null)
  const [checkout, setCheckout] = useState<Checkout | null>(null)
  const [checkoutError, setCheckoutError] = useState('')
  const [paymentKind, setPaymentKind] = useState<PaymentKind>('balance')
  const [selectedPlan, setSelectedPlan] = useState<number>()
  const [history, setHistory] = useState<PaymentHistoryItem[]>()
  const [historyError, setHistoryError] = useState('')
  const [checkoutReload, setCheckoutReload] = useState(0), [historyReload, setHistoryReload] = useState(0)
  const [method, setMethod] = useState(''), [amount, setAmount] = useState('')
  const [order, setOrder] = useState<RechargeOrder | null>(null)
  const [checking, setChecking] = useState(false), [pollPaused, setPollPaused] = useState(false)

  const apply = (value: MemberState) => {
    setMember(value)
    if (value.logged_in) onAuthChange?.(true)
    else { clearMemberKey(); onAuthChange?.(false) }
    setOrder(current => current?.account === value.user?.id ? current : null)
  }
  useEffect(() => {
    let active = true
    clearMemberKey()
    void memberRequest<MemberState>('status').then(async value => {
      if (value.logged_in) {
        value = await memberRequest<MemberState>('refresh')
        if (value.key_status === 'bound') {
          const result = await memberRequest<{ key: string }>('key')
          if (result.key) setMemberKey(result.key)
          else clearMemberKey()
        }
      }
      if (active) apply(value)
    }).catch(() => { if (active) { clearMemberKey(); onAuthChange?.(false) } })
    return () => { active = false }
  }, [])
  useEffect(() => {
    if (!open) return
    let active = true
    setLoading(true); setError(''); setNotice(''); setPassword(''); setConfirmation('')
    clearMemberKey()
    void memberRequest<MemberState>('status').then(async current => {
      if (current.logged_in) {
        current = await memberRequest<MemberState>('refresh')
        if (current.key_status === 'bound') {
          const result = await memberRequest<{ key: string }>('key')
          if (result.key) setMemberKey(result.key)
          else clearMemberKey()
        } else clearMemberKey()
      }
      if (!active) return
      apply(current)
      setNickname(current.user?.username || '')
      if (!current.logged_in && !current.requires_2fa) {
        const config = await memberRequest<AuthSettings>('settings')
        if (active) { setSettings(config); if (config.registration_enabled === false) setMode('login') }
      }
    }).catch(error => { clearMemberKey(); if (active) setError(error.message) }).finally(() => { if (active) setLoading(false) })
    return () => { active = false }
  }, [open, reload])
  useEffect(() => {
    if (countdown <= 0) return
    const timer = setTimeout(() => setCountdown(value => value - 1), 1000)
    return () => clearTimeout(timer)
  }, [countdown])

  const perform = async (action: () => Promise<void>) => {
    setBusy(true); setError(''); setNotice('')
    try { await action() } catch (error) { setError((error as Error).message) } finally { setBusy(false) }
  }
  const authenticate = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    void perform(async () => {
      clearMemberKey()
      if (mode === 'register' && !member?.requires_2fa && password !== confirmation) throw new Error('两次输入的密码不一致')
      const value = await memberRequest<MemberState>(member?.requires_2fa ? '2fa' : mode, member?.requires_2fa
        ? { code } : { email, password, ...(mode === 'register' ? { verify_code: code, invitation_code: invitation || undefined, promo_code: promo || undefined } : {}) })
      apply(value); setNickname(value.user?.username || ''); setPassword(''); setConfirmation(''); setCode('')
      if (value.logged_in) {
        toast.success(mode === 'register' ? '注册成功，已登录' : '登录成功')
        const refreshed = await memberRequest<MemberState>('refresh')
        apply(refreshed)
        const result = await memberRequest<{ key: string }>('key')
        if (!result.key) throw new Error('Plus 分组暂无可用 API Key，请先开通会员')
        setMemberKey(result.key)
      }
    })
  }
  const logout = () => perform(async () => {
    clearMemberKey()
    apply(await memberRequest<MemberState>('logout'))
    setSettings(await memberRequest<AuthSettings>('settings'))
    setMode('login'); setCode(''); setPassword(''); setAvatarChange(undefined); setHistory(undefined)
  })
  const syncKey = () => perform(async () => {
    clearMemberKey()
    const value = await memberRequest<MemberState>('sync-key')
    apply(value)
    if (value.logged_in && value.key_status === 'bound') {
      const result = await memberRequest<{ key: string }>('key')
      if (!result.key) throw new Error('Plus 分组暂无可用 API Key，请先开通会员')
      setMemberKey(result.key)
      setNotice('Plus API Key 已更新到当前浏览器会话')
    }
    if (!value.logged_in) setSettings(await memberRequest<AuthSettings>('settings'))
  })
  const refreshAccount = () => perform(async () => {
    clearMemberKey()
    const value = await memberRequest<MemberState>('refresh')
    apply(value)
    if (value.logged_in && value.key_status === 'bound') {
      const result = await memberRequest<{ key: string }>('key')
      if (!result.key) throw new Error('Plus 分组暂无可用 API Key，请先开通会员')
      setMemberKey(result.key)
    }
    setNotice('会员信息已刷新')
    if (!value.logged_in) setSettings(await memberRequest<AuthSettings>('settings'))
  })
  const chooseAvatar = (file?: File) => {
    if (!file) return
    void perform(async () => {
      if (!avatarTypes.includes(file.type)) throw new Error('请选择 PNG、JPG、WebP 或 GIF 图片')
      if (file.size > 5 * 1024 * 1024) throw new Error('头像不能超过 5 MB')
      const value = await new Promise<string>((resolve, reject) => {
        const reader = new FileReader()
        reader.onload = () => resolve(String(reader.result))
        reader.onerror = () => reject(new Error('无法读取头像图片'))
        reader.readAsDataURL(file)
      })
      setAvatarChange(value)
    })
  }
  const saveProfile = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    void perform(async () => {
      if (nickname.trim() !== (member?.user?.username || '')) {
        const value = await memberRequest<MemberState>('update-profile', { username: nickname.trim() })
        apply(value)
        setNickname(value.user?.username || '')
      }
      if (avatarChange !== undefined) {
        apply(await memberRequest<MemberState>('update-profile', { avatar_url: avatarChange }))
        setAvatarChange(undefined)
      }
      setNotice('资料已保存')
    })
  }
  const accountId = member?.user?.id
  useEffect(() => {
    if (!open || loading || accountId == null) return
    let active = true
    setCheckout(null); setCheckoutError('')
    void memberRequest<Checkout>('checkout').then(config => {
      if (!active) return
      setCheckout(config)
      setMethod(Object.keys(config.methods)[0] || '')
      setAmount(String(Math.max(config.global_min || 0.01, Math.min(config.global_max || 10, 10))))
      setSelectedPlan(config.plans?.[0]?.id)
      setPaymentKind(config.balance_disabled ? 'subscription' : 'balance')
    }).catch(error => { if (active) setCheckoutError(error.message) })
    return () => { active = false }
  }, [open, loading, accountId, checkoutReload])

  useEffect(() => {
    if (!open || loading || accountId == null) return
    let active = true
    setHistoryError('')
    void memberRequest<PaymentHistoryItem[]>('payment-history').then(items => {
      if (active) setHistory(items)
    }).catch(error => { if (active) setHistoryError(error.message) })
    return () => { active = false }
  }, [open, loading, accountId, historyReload])

  const createOrder = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    if (!member?.user || busy) return
    const account = member.user.id
    void perform(async () => {
      const result = await memberRequest<PaymentOrder>('create-order', {
        payment_type: method, order_type: paymentKind,
        ...(paymentKind === 'subscription' ? { plan_id: selectedPlan } : { amount: Number(amount) }),
      })
      setOrder({ ...result, order_type: paymentKind, method, account }); setPollPaused(false)
      setHistoryReload(value => value + 1)
    })
  }
  const checkOrder = useCallback(async (orderId: string, account: string | number) => {
    const latest = await memberRequest<PaymentOrder>('payment-status', { order_id: orderId })
    setOrder(current => current?.order_id === orderId ? {
      ...current, ...latest, order_type: latest.order_type || current.order_type, qr_code: latest.qr_code || current.qr_code, pay_url: latest.pay_url || current.pay_url,
      currency: latest.currency || current.currency, pay_amount: latest.pay_amount ?? current.pay_amount,
    } : current)
    if (latest.balance !== undefined && latest.balance !== null) {
      setMember(current => current?.user?.id === account ? {
        ...current, user: { ...current.user, balance: latest.balance, total_recharged: latest.total_recharged ?? current.user.total_recharged },
      } : current)
    }
    if (closedOrders.includes(latest.status)) setHistoryReload(value => value + 1)
    if (latest.status === 'completed' && latest.order_type === 'subscription') {
      void memberRequest<MemberState>('refresh').then(value => {
        setMember(current => current?.user?.id === account && value.user?.id === account ? value : current)
      }).catch(() => {})
    }
    return latest.status
  }, [])
  const orderId = order?.order_id, orderAccount = order?.account
  const orderClosed = !!order && closedOrders.includes(order.status)
  useEffect(() => {
    if (!open || !orderId || orderAccount === undefined || orderClosed || pollPaused || checking) return
    let active = true, count = 0
    let timer: ReturnType<typeof setTimeout>
    const poll = async () => {
      let status = ''
      try { status = await checkOrder(orderId, orderAccount) } catch { /* The next check may succeed. */ }
      if (!active || closedOrders.includes(status)) return
      if (++count >= 60) setPollPaused(true)
      else timer = setTimeout(poll, 3000)
    }
    timer = setTimeout(poll, 3000)
    return () => { active = false; clearTimeout(timer) }
  }, [open, orderId, orderAccount, orderClosed, pollPaused, checking, checkOrder])
  const checkPayment = async () => {
    if (!orderId || orderAccount === undefined || checking) return
    setChecking(true); setError('')
    try { await checkOrder(orderId, orderAccount); setPollPaused(false) }
    catch (error) { setError((error as Error).message) }
    finally { setChecking(false) }
  }
  const minimum = Math.max(0.01, checkout?.global_min || 0, checkout?.methods[method]?.single_min || 0)
  const maximum = Math.min(checkout?.global_max || 1_000_000, checkout?.methods[method]?.single_max || 1_000_000)
  const displayName = member?.user?.username || member?.user?.email || '会员中心'
  const unavailable = busy || loading

  return <>
    <button className="member-trigger" aria-label="会员中心" title={member?.logged_in ? `${displayName} · 会员中心` : '会员中心 · 登录 / 注册'} onClick={() => setOpen(true)}>
      <UserRound size={16} /><span>{member?.logged_in ? displayName : '会员中心'}</span>
    </button>
    <Dialog open={open} onOpenChange={value => { if (!busy) { setOpen(value); if (!value) { setPassword(''); setConfirmation(''); setAvatarChange(undefined); setCheckout(null); setHistory(undefined) } } }}>
      <DialogContent className={`member-dialog${member?.logged_in ? ' member-dashboard' : ''}`}>
        <DialogHeader className="member-dialog-head">
          <div><DialogTitle>会员中心</DialogTitle><DialogDescription>{member?.logged_in ? 'Sub2API 会员账户' : '已有 Sub2API 账号可直接登录，首次使用请注册。'}</DialogDescription></div>
          {member?.logged_in && <button type="button" className="member-control member-logout" disabled={unavailable} onClick={() => void logout()}><LogOut size={14} />退出登录</button>}
        </DialogHeader>
        <div className="member-body" key={member?.logged_in ? 'dashboard' : 'login'}>
          {error && <div className="member-error" role="alert">{error}{!member?.logged_in && <button type="button" className="member-control" disabled={unavailable} onClick={() => setReload(value => value + 1)}>重试连接</button>}</div>}
          {notice && <p className="member-success" role="status">{notice}</p>}
          {loading ? <div className="member-loading"><RefreshCw className="member-spin" size={16} />正在读取会员资料…</div> : member?.logged_in ? <>
            <section className="member-card member-overview" aria-label="账户概览">
              <div className="member-identity">
                <MemberAvatar url={member.user?.avatar_url} />
                <div><h3>{displayName}</h3><p>{member.user?.email}</p><span className="member-status">正常</span></div>
              </div>
              <div className="member-stats">
                <div><span>可用余额</span><strong>{money(member.user?.balance, 'CNY', 4)}</strong></div>
                <a className="member-stat-link" href="https://work.weixin.qq.com/kfid/kfcfaec8adebaac7072" target="_blank" rel="noopener noreferrer" aria-label="联系客服">
                  <span>客户链接</span><strong>联系客服 <ExternalLink size={13} /></strong>
                </a>
                <div><span>账号并发</span><strong>{member.user?.concurrency ?? '—'}</strong></div>
                <div><span>用户编号</span><strong>{member.user?.id == null ? '—' : `#${member.user.id}`}</strong></div>
              </div>
            </section>
            <div className="member-columns">
              <div className="member-column">
                <section className="member-card" aria-labelledby="member-profile-title">
                  <div className="member-section-head"><div><h3 id="member-profile-title">资料与头像</h3><p>修改后会同步保存到 Sub2API 会员账号。</p></div></div>
                  <form className="member-profile-grid" onSubmit={saveProfile}>
                    <div>
                      <MemberAvatar url={avatarChange ?? member.user?.avatar_url} preview />
                      <input type="file" ref={avatarInput} hidden accept={avatarTypes.join(',')} onChange={event => { chooseAvatar(event.target.files?.[0]); event.target.value = '' }} />
                      <div className="member-avatar-actions">
                        <button className="member-control" type="button" disabled={unavailable} onClick={() => avatarInput.current?.click()}>上传头像</button>
                        {(avatarChange || member.user?.avatar_url) && avatarChange !== '' && <button className="member-control" type="button" disabled={unavailable} onClick={() => setAvatarChange('')}>移除头像</button>}
                      </div>
                    </div>
                    <div className="member-form">
                      <label>用户名<input type="text" required maxLength={100} value={nickname} onChange={event => setNickname(event.target.value)} /></label>
                      <button type="submit" className="member-primary" disabled={unavailable}>{busy ? '正在处理…' : '保存资料'}</button>
                    </div>
                  </form>
                </section>
                <section className="member-card" aria-labelledby="member-subscription-title">
                  <div className="member-section-head">
                    <div><h3 id="member-subscription-title">我的订阅</h3><p>订阅信息已同步</p></div>
                    <button type="button" className="member-control" disabled={unavailable} onClick={() => void refreshAccount()}>刷新</button>
                  </div>
                  {member.subscriptions?.length ? <div className="member-list">
                    {member.subscriptions.map((item, index) => <div className="member-list-row" key={item.id ?? index}>
                      <div><strong>{item.group_name || item.group?.name || 'Plus'}</strong><small>到期 {dateLabel(item.expires_at)}</small></div>
                      <span className="member-status">{item.status === 'active' ? '生效中' : item.status || '—'}</span>
                    </div>)}
                  </div> : <p className="member-empty">暂无可显示的订阅记录</p>}
                </section>
                <section className="member-card" aria-labelledby="member-payment-title">
                  <div className="member-section-head"><div><h3 id="member-payment-title">充值 / 购买服务</h3><p>支付由 Sub2API 完成，充值到账后余额会自动刷新。</p></div></div>
                  <div className="member-tabs member-payment-tabs" role="group" aria-label="购买类型">
                    <button type="button" className={paymentKind === 'balance' ? 'active' : ''} aria-pressed={paymentKind === 'balance'} disabled={unavailable || !!checkout?.balance_disabled || (!!order && !orderClosed)} onClick={() => { setPaymentKind('balance'); setOrder(null) }}>余额充值</button>
                    <button type="button" className={paymentKind === 'subscription' ? 'active' : ''} aria-pressed={paymentKind === 'subscription'} disabled={unavailable || (!!order && !orderClosed)} onClick={() => { setPaymentKind('subscription'); setOrder(null) }}>购买套餐</button>
                  </div>
                  {order ? <div className="member-payment-result" aria-live="polite">
                    <strong>{order.status === 'completed' && order.order_type === 'subscription' ? '套餐购买成功' : paymentStatus[order.status] || '正在处理'}</strong>
                    <p>{paymentName(order.method)} · {money(order.pay_amount ?? order.amount, order.currency)}</p>
                    {!orderClosed && order.status === 'pending' && <PaymentQr key={order.order_id} order={order} />}
                    {order.out_trade_no && <small>订单号 {order.out_trade_no}</small>}
                    {!orderClosed && <button type="button" className="member-control" disabled={checking} onClick={() => void checkPayment()}>{checking ? '查询中…' : '查询支付状态'}</button>}
                    {orderClosed && <button type="button" className="member-control" disabled={unavailable} onClick={() => { setOrder(null); setCheckoutReload(value => value + 1) }}>继续充值或购买</button>}
                  </div> : checkoutError ? <div className="member-error">{checkoutError} <button type="button" className="member-control" onClick={() => setCheckoutReload(value => value + 1)}>重试</button></div>
                    : !checkout ? <p className="member-empty">正在读取支付方式…</p>
                    : !method ? <p className="member-empty">当前没有可用的微信或支付宝支付方式。</p>
                    : <form className="member-form" onSubmit={createOrder}>
                      <div className="member-methods" role="group" aria-label="支付方式">{Object.keys(checkout.methods).map(value => <button type="button" key={value} className={`member-control${value === method ? ' active' : ''}`} aria-pressed={value === method} disabled={unavailable} onClick={() => setMethod(value)}>{paymentName(value)}</button>)}</div>
                      {paymentKind === 'balance' ? <label>充值金额（{checkout.methods[method]?.currency || 'CNY'}）
                        <input required type="number" min={minimum} max={maximum} step="0.01" value={amount} onChange={event => setAmount(event.target.value)} />
                      </label> : checkout.plans?.length ? <div className="member-plans" role="group" aria-label="Plus 套餐">
                        {checkout.plans.map(plan => <button type="button" key={plan.id} className={`member-plan${selectedPlan === plan.id ? ' active' : ''}`} disabled={unavailable} aria-pressed={selectedPlan === plan.id} onClick={() => setSelectedPlan(plan.id)}>
                          <strong>{plan.name || 'Plus 套餐'}</strong><span>{money(plan.price, plan.currency)}{plan.validity_days ? ` · ${plan.validity_days} ${plan.validity_unit || '天'}` : ''}</span>{plan.description && <small>{plan.description}</small>}
                        </button>)}
                      </div> : <p className="member-empty">暂无可购买的 Plus 套餐。</p>}
                      <button type="submit" className="member-primary member-submit" disabled={unavailable || (paymentKind === 'subscription' && !selectedPlan)}>{paymentKind === 'subscription' ? '生成套餐支付二维码' : '生成充值二维码'}</button>
                    </form>}
                </section>
                <section className="member-card" aria-labelledby="member-history-title">
                  <div className="member-section-head"><div><h3 id="member-history-title">充值记录</h3><p>最近的支付订单会显示在这里。</p></div><button type="button" className="member-control" disabled={unavailable} onClick={() => setHistoryReload(value => value + 1)}>刷新</button></div>
                  {historyError ? <p className="member-error">{historyError}</p> : history?.length ? <div className="member-list">
                    {history.map((item, index) => <div className="member-list-row" key={item.id ?? item.out_trade_no ?? index}>
                      <div><strong>{item.order_type === 'subscription' ? '会员套餐' : '余额充值'} · {money(item.pay_amount ?? item.amount, item.currency)}</strong><small>{dateLabel(item.created_at)}{item.out_trade_no ? ` · ${item.out_trade_no}` : ''}</small></div>
                      <span className="member-status">{paymentStatus[item.status?.toLowerCase()] || item.status || '—'}</span>
                    </div>)}
                  </div> : <p className="member-empty">{history ? '暂无充值或购买记录' : '正在读取充值记录…'}</p>}
                </section>
              </div>
              <aside className="member-column member-side-column">
                <section className="member-card">
                  <h3>账号信息</h3>
                  <dl className="member-details">
                    <div><dt>账号角色</dt><dd>{member.user?.role || '—'}</dd></div>
                    <div><dt>注册时间</dt><dd>{dateLabel(member.user?.created_at)}</dd></div>
                    <div><dt>累计充值</dt><dd>{money(member.user?.total_recharged)}</dd></div>
                  </dl>
                </section>
                <section className="member-card member-help">
                  <h3>会员服务</h3>
                  <p>大众剪辑的生成服务与 Sub2API Plus 分组绑定。会员套餐、余额和支付状态以 Sub2API 会员中心为准。</p>
                  <a className="member-link" href={member.site_url} target="_blank" rel="noopener noreferrer">打开 Sub2API 会员中心 <ExternalLink size={13} /></a>
                  <div className="member-key">
                    <p className={member.key_status === 'bound' ? 'member-success' : ''}><KeyRound size={14} />{member.key_error || keyStatusText[member.key_status] || '等待同步'}</p>
                    <small>API Key 只缓存于当前浏览器会话，退出登录或关闭浏览器后失效。</small>
                    <button className="member-control" type="button" disabled={unavailable} onClick={() => void syncKey()}><RefreshCw size={14} />重新同步 Plus</button>
                  </div>
                </section>
              </aside>
            </div>
          </> : <>
            {!member?.requires_2fa && <div className="member-tabs"><button type="button" disabled={unavailable} className={mode === 'login' ? 'active' : ''} onClick={() => { setMode('login'); setError(''); setPassword(''); setConfirmation('') }}>登录</button>{settings?.registration_enabled !== false && <button type="button" disabled={unavailable} className={mode === 'register' ? 'active' : ''} onClick={() => { setMode('register'); setError(''); setPassword(''); setConfirmation('') }}>注册</button>}</div>}
            <form className="member-form" onSubmit={authenticate}>
              {member?.requires_2fa ? <label>两步验证码<input autoFocus required inputMode="numeric" autoComplete="one-time-code" value={code} onChange={event => setCode(event.target.value)} placeholder="输入身份验证器中的验证码" /></label> : <>
                <label>邮箱<input aria-label="会员邮箱" required type="email" autoComplete="email" value={email} onChange={event => setEmail(event.target.value)} placeholder="请输入注册邮箱" /></label>
                <label>密码<input aria-label="会员密码" required type="password" autoComplete={mode === 'register' ? 'new-password' : 'current-password'} value={password} onChange={event => setPassword(event.target.value)} placeholder={mode === 'register' ? '设置登录密码' : '请输入密码'} /></label>
                {mode === 'register' && <>
                  <label>确认密码<input aria-label="确认密码" required type="password" autoComplete="new-password" value={confirmation} onChange={event => setConfirmation(event.target.value)} placeholder="再次输入密码" /></label>
                  {settings?.email_verify_enabled && <label>邮箱验证码<div className="member-code"><input aria-label="邮箱验证码" required autoComplete="one-time-code" value={code} onChange={event => setCode(event.target.value)} placeholder="输入邮件中的验证码" /><button type="button" disabled={unavailable || countdown > 0 || !email} onClick={() => void perform(async () => { const result = await memberRequest<{ countdown: number }>('send-code', { email }); setCountdown(result.countdown || 60); setNotice('验证码已发送，请检查邮箱') })}>{countdown > 0 ? `${countdown}s 后重发` : '发送验证码'}</button></div></label>}
                  {settings?.invitation_code_enabled && <label>邀请码<input required value={invitation} onChange={event => setInvitation(event.target.value)} /></label>}
                  {settings?.promo_code_enabled && <label>优惠码（选填）<input value={promo} onChange={event => setPromo(event.target.value)} /></label>}
                </>}
              </>}
              {settings?.turnstile_enabled && <p className="member-error">会员站已开启安全验证，请联系管理员为本地剪辑台配置验证方式。</p>}
              <button type="submit" className="member-primary" disabled={unavailable || (!member?.requires_2fa && (!settings || settings.turnstile_enabled))}>{busy ? '正在处理…' : member?.requires_2fa ? '验证并登录' : mode === 'register' ? '注册并登录' : '登录'}</button>
              {member?.requires_2fa && <button type="button" disabled={unavailable} onClick={() => void logout()}>返回登录</button>}
            </form>
            <p className="member-hint">登录后自动获取可用 API Key，无需手动粘贴到生成窗口。</p>
            {member?.site_url && <a className="member-site" href={member.site_url} target="_blank" rel="noopener noreferrer">打开会员网站<ExternalLink size={13} /></a>}
          </>}
        </div>
      </DialogContent>
    </Dialog>
  </>
}
