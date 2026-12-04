/**
 * Member checkout gateways: what the payment dialogs show for a NOWPayments
 * or a SoncoPay payment.
 *
 * The server decides the gateway of a NEW payment (GET /payments/checkout-gateway)
 * and every payment keeps its own gateway. A SoncoPay payment is paid on
 * SoncoPay's secure hosted page (crypto, mobile money or card); the browser only
 * ever opens that page and then asks OUR server for the status. Nothing is
 * credited from the browser: the server confirms with SoncoPay itself.
 */

export type CheckoutGateway = 'nowpayments' | 'soncopay'

/** What a NEW payment can use now: a gateway, or none (no silent fallback to a gateway that is off). */
export type CheckoutAvailability = CheckoutGateway | 'unavailable'

export const CHECKOUT_UNAVAILABLE_TEXT = 'Payments are temporarily unavailable. Please try again later.'

/** The server refused a NEW payment because no gateway can take one now (503 CHECKOUT_UNAVAILABLE). */
export class CheckoutUnavailableError extends Error {
  constructor(message: string = CHECKOUT_UNAVAILABLE_TEXT) {
    super(message)
    this.name = 'CheckoutUnavailableError'
  }
}

/**
 * Reads the server's /payments/checkout-gateway answer. Fails closed: a gateway only when the server says
 * available true AND names a known gateway; anything else (missing, malformed, 'none') is 'unavailable'.
 */
export function parseCheckoutGateway(data: unknown): CheckoutAvailability {
  if (!data || typeof data !== 'object') return 'unavailable'
  const { provider, available } = data as { provider?: unknown; available?: unknown }
  if (available !== true) return 'unavailable'
  return provider === 'soncopay' || provider === 'nowpayments' ? provider : 'unavailable'
}

/**
 * How a member pays through SoncoPay: only the methods the server lists for the account. A code is
 * usdt_bsc, usdt_trc20, card, or "mm:" + a mobile money method (one operator in one or more countries).
 */
export type SoncoPayMethodKind = 'crypto' | 'card' | 'mobile_money'
export type SoncoPayMethod = string

export interface SoncoPayMethodOption {
  code: SoncoPayMethod
  kind: SoncoPayMethodKind
  label: string
  countries: string[]
  currency: string | null
}

export const SONCOPAY_METHOD_LABELS: Record<string, string> = {
  usdt_bsc: 'USDT on BNB Smart Chain (BEP20)',
  usdt_trc20: 'USDT on Tron (TRC20)',
  card: 'Bank card',
}

const USDT_BSC_ONLY: SoncoPayMethodOption[] = [
  { code: 'usdt_bsc', kind: 'crypto', label: SONCOPAY_METHOD_LABELS.usdt_bsc, countries: [], currency: null },
]

function validCode(code: unknown, kind: unknown): boolean {
  if (typeof code !== 'string') return false
  if (kind === 'mobile_money') return /^mm:[a-z0-9_]{1,17}$/.test(code)
  return code === 'usdt_bsc' || code === 'usdt_trc20' || code === 'card'
}

/**
 * Mobile money is offered (and its phone step shown) only while the server says its switch
 * (SONCOPAY_MOBILE_MONEY_ENABLED) is on. A missing or other value means off.
 */
export function mobileMoneyEnabled(data: unknown): boolean {
  return !!data && typeof data === 'object' && (data as { mobile_money_enabled?: unknown }).mobile_money_enabled === true
}

/**
 * The SoncoPay methods in the server's /payments/checkout-gateway answer, in its order. Anything that is
 * not a known method is dropped; an answer without a list (an older server) means USDT on BSC only.
 * Mobile money methods are dropped unless the answer says mobile money is switched on.
 */
export function parseSoncoPayMethods(data: unknown): SoncoPayMethodOption[] {
  const listed = data && typeof data === 'object' ? (data as { methods?: unknown }).methods : undefined
  if (!Array.isArray(listed)) return USDT_BSC_ONLY
  const mobileMoneyOn = mobileMoneyEnabled(data)
  const seen = new Set<string>()
  const out: SoncoPayMethodOption[] = []
  for (const item of listed) {
    if (!item || typeof item !== 'object') continue
    const m = item as Record<string, unknown>
    const kind = m.kind === 'card' || m.kind === 'mobile_money' ? m.kind : 'crypto'
    if (kind === 'mobile_money' && !mobileMoneyOn) continue
    if (!validCode(m.code, kind) || seen.has(m.code as string)) continue
    seen.add(m.code as string)
    out.push({
      code: m.code as string,
      kind: kind as SoncoPayMethodKind,
      label: typeof m.label === 'string' && m.label ? m.label : SONCOPAY_METHOD_LABELS[m.code as string] ?? (m.code as string),
      countries: Array.isArray(m.countries) ? m.countries.filter((c): c is string => typeof c === 'string') : [],
      currency: typeof m.currency === 'string' ? m.currency : null,
    })
  }
  return out.length ? out : USDT_BSC_ONLY
}

/** The label of a stored method code (a payment the server already holds). */
export function soncopayMethodLabel(code: string | null | undefined, options: SoncoPayMethodOption[] = []): string {
  const known = options.find((o) => o.code === code)
  if (known) return known.label
  if (code && SONCOPAY_METHOD_LABELS[code]) return SONCOPAY_METHOD_LABELS[code]
  if (code && code.startsWith('mm:')) return `Mobile money (${code.slice(3)})`
  return SONCOPAY_METHOD_LABELS.usdt_bsc
}

/** The member-facing state of a SoncoPay payment, as the server reports it. */
export type PaymentState = 'pending' | 'awaiting_confirmation' | 'paid' | 'expired' | 'failed' | 'partial' | 'refunded'

export function isSoncoPay(payment: { provider?: string | null } | null | undefined): boolean {
  return payment?.provider === 'soncopay'
}

/**
 * The hosted checkout page, or null. Only an https page on SoncoPay's own
 * domain is ever opened (never a value that could run script or leave for
 * another site).
 */
export function safeCheckoutUrl(url: string | null | undefined): string | null {
  if (!url) return null
  try {
    const parsed = new URL(url)
    const host = parsed.hostname.toLowerCase()
    if (parsed.protocol !== 'https:') return null
    if (host !== 'soncopay.com' && !host.endsWith('.soncopay.com')) return null
    return parsed.toString()
  } catch {
    return null
  }
}

const STATE_TEXT: Record<PaymentState, string> = {
  pending: 'Waiting for your payment on the secure SoncoPay page.',
  awaiting_confirmation: 'Payment detected. Waiting for confirmation…',
  paid: 'Payment confirmed.',
  expired: 'This payment expired before it was paid. Start a new payment.',
  failed: 'The payment failed. Nothing was charged for this order. Start a new payment.',
  partial: 'Part of the amount arrived. Send the rest shown on the SoncoPay page before it expires.',
  refunded: 'This payment was refunded.',
}

/** One sentence for a SoncoPay payment state (pending when unknown). */
export function paymentStateText(state: string | null | undefined): string {
  return STATE_TEXT[(state as PaymentState) in STATE_TEXT ? (state as PaymentState) : 'pending']
}

/** A SoncoPay state after which nothing more will happen for this payment. */
export function isFinalState(state: string | null | undefined): boolean {
  return state === 'paid' || state === 'expired' || state === 'failed' || state === 'refunded'
}

/**
 * SoncoPay mobile money (phone approval on MyHigh5's own page). The server reads SoncoPay and reports the
 * member's step; the browser never decides that a payment succeeded or failed.
 */
export type MobileMoneyStage =
  | 'created' | 'awaiting_phone' | 'initiating' | 'awaiting_authorization' | 'awaiting_customer' | 'declined'
  | 'processing' | 'pending_verification' | 'successful' | 'failed' | 'expired' | 'cancelled' | 'refunded'

export interface MobileMoneyView {
  stage: MobileMoneyStage
  action: string | null
  phone_masked: string | null
  pay_amount: string | null
  pay_currency: string | null
  operator: string | null
  operator_url: string | null
  last_error: string | null
  expires_at: string | null
}

const STAGE_TEXT: Record<MobileMoneyStage, string> = {
  created: 'Preparing your payment',
  awaiting_phone: 'Enter your mobile money number to receive the payment request',
  initiating: 'Connecting to your payment provider',
  awaiting_authorization: 'Check your phone to authorize the payment',
  awaiting_customer: 'Complete the payment on your operator page',
  declined: 'The payment request was declined or not completed. Nothing was charged. You can send a new request.',
  processing: 'Your payment is being processed',
  pending_verification: 'We are confirming your payment',
  successful: 'Payment completed successfully',
  failed: 'The payment could not be completed. Nothing was charged for this order.',
  expired: 'Your payment request has expired. Start a new payment.',
  cancelled: 'Your payment request was cancelled.',
  refunded: 'This payment was refunded.',
}

export function mobileMoneyStageText(stage: string | null | undefined): string {
  return STAGE_TEXT[(stage as MobileMoneyStage) in STAGE_TEXT ? (stage as MobileMoneyStage) : 'pending_verification']
}

/** A step after which nothing more will happen on the phone for this payment. */
export function isFinalStage(stage: string | null | undefined): boolean {
  return stage === 'successful' || stage === 'failed' || stage === 'expired' || stage === 'cancelled' ||
    stage === 'refunded'
}

export function isMobileMoneyMethod(code: string | null | undefined): boolean {
  return typeof code === 'string' && /^mm:[a-z0-9_]{1,17}$/.test(code)
}

/** "UG" -> "Uganda" (the browser's own names; the code itself when the browser has none). */
export function countryName(code: string): string {
  try {
    const names = new Intl.DisplayNames(['en'], { type: 'region' })
    return names.of(code.toUpperCase()) || code
  } catch {
    return code
  }
}

/** Status checks while a mobile money request waits: every 5 s at first, then every 15 s, then every 30 s. */
export function mobileMoneyPollDelay(elapsedMs: number): number {
  if (elapsedMs < 2 * 60_000) return 5_000
  if (elapsedMs < 10 * 60_000) return 15_000
  return 30_000
}

/** After this long without a final answer the page says so (it keeps the payment, never fails it). */
export const PAYMENT_SLOW_AFTER_MS = 10 * 60_000
/** Automatic checks stop after this long; the member can still check by hand, the server keeps reconciling. */
export const PAYMENT_POLL_STOP_AFTER_MS = 45 * 60_000

export const PAYMENT_SLOW_TEXT =
  'Your payment has not yet been confirmed. You can check its status again or return later to review the ' +
  'transaction. Please do not initiate another payment if funds have already been deducted.'

export const MOBILE_MONEY_PIN_NOTICE = 'Never enter your mobile money PIN on MyHigh5. Enter it only on your phone.'
