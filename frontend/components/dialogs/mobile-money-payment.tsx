'use client'

/**
 * SoncoPay mobile money on MyHigh5's own page.
 *
 * 1. Shows SoncoPay's own figure for THIS payment in the operator's currency (operator fee included).
 * 2. The member types the number that will approve; the server checks it and sends ONE request to the phone.
 * 3. The page then follows SoncoPay's answer (awaiting authorization, declined, paid...), checking every few
 *    seconds at first and less often later, says so when it takes long, and never decides by itself that the
 *    payment failed. The server keeps reconciling the payment after the page is closed.
 *
 * MyHigh5 never asks for the mobile money PIN.
 */
import { useCallback, useEffect, useRef, useState } from 'react'
import { AlertCircle, CheckCircle2, ExternalLink, Loader2, Smartphone } from 'lucide-react'

import { Button } from '@/components/ui/button'
import {
  MOBILE_MONEY_PIN_NOTICE,
  PAYMENT_POLL_STOP_AFTER_MS,
  PAYMENT_SLOW_AFTER_MS,
  PAYMENT_SLOW_TEXT,
  countryName,
  isFinalStage,
  mobileMoneyPollDelay,
  mobileMoneyStageText,
  safeCheckoutUrl,
  type MobileMoneyView,
} from '@/lib/payment-gateway'
import {
  MobileMoneyRequestError,
  paymentService,
  type MobileMoneyQuote,
  type MobileMoneyQuoteResponse,
} from '@/services/payment-service'

type Translate = (key: string) => string | undefined

export interface MobileMoneyPaymentProps {
  depositId: number
  orderId: string
  priceAmount: number
  priceCurrency: string
  methodLabel: string
  checkoutUrl?: string | null
  t?: Translate
  /** Called once when the server reports the payment confirmed. */
  onConfirmed?: () => void | Promise<void>
}

const FORM_STAGES = new Set(['awaiting_phone', 'declined', 'created'])

function formatAmount(value: string | null | undefined, currency: string | null | undefined): string {
  if (!value) return '—'
  const n = Number(value)
  const text = Number.isFinite(n) ? n.toLocaleString('en-US', { maximumFractionDigits: 2 }) : value
  return currency ? `${text} ${currency}` : text
}

/** A rough check only (8 to 15 digits); the server checks the number for the operator's country. */
function looksLikePhone(value: string): boolean {
  const digits = value.replace(/\D/g, '')
  return digits.length >= 8 && digits.length <= 15 && /^[+\d\s\-().]+$/.test(value.trim())
}

export function MobileMoneyPayment({
  depositId, orderId, priceAmount, priceCurrency, methodLabel, checkoutUrl, t, onConfirmed,
}: MobileMoneyPaymentProps) {
  const tr = useCallback((key: string, fallback: string) => (t?.(key) || fallback), [t])
  const [info, setInfo] = useState<MobileMoneyQuoteResponse | null>(null)
  const [quote, setQuote] = useState<MobileMoneyQuote | null>(null)
  const [loadingQuote, setLoadingQuote] = useState(true)
  const [view, setView] = useState<MobileMoneyView | null>(null)
  const [phone, setPhone] = useState('')
  const [sending, setSending] = useState(false)
  const [checking, setChecking] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [confirmed, setConfirmed] = useState(false)
  const [slow, setSlow] = useState(false)
  const [pollingStopped, setPollingStopped] = useState(false)
  const pollStart = useRef<number | null>(null)
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null)
  const confirmedRef = useRef(false)
  const mounted = useRef(true)

  const token = () => (typeof window === 'undefined' ? null : localStorage.getItem('access_token'))

  const markConfirmed = useCallback(async () => {
    if (confirmedRef.current) return
    confirmedRef.current = true
    setConfirmed(true)
    try {
      await Promise.resolve(onConfirmed?.())
    } catch {
      /* the parent logs its own errors */
    }
  }, [onConfirmed])

  /** Reads the payment (the server asks SoncoPay). A network error changes nothing. */
  const readStatus = useCallback(async (): Promise<MobileMoneyView | null> => {
    const tk = token()
    if (!tk) return null
    try {
      const status = await paymentService.getPaymentStatus(tk, depositId)
      if (!mounted.current) return null
      if (status.is_confirmed) {
        await markConfirmed()
        return status.mobile_money ?? { stage: 'successful' } as MobileMoneyView
      }
      if (status.mobile_money) setView(status.mobile_money)
      else if (status.status === 'expired') setView((v) => ({ ...(v ?? {} as MobileMoneyView), stage: 'expired' }))
      else if (status.status === 'failed') setView((v) => ({ ...(v ?? {} as MobileMoneyView), stage: 'failed' }))
      return status.mobile_money ?? null
    } catch {
      return null
    }
  }, [depositId, markConfirmed])

  const stopPolling = () => {
    if (timer.current) clearTimeout(timer.current)
    timer.current = null
  }

  const schedule = useCallback(() => {
    stopPolling()
    if (pollStart.current === null) pollStart.current = Date.now()
    const elapsed = Date.now() - pollStart.current
    if (elapsed >= PAYMENT_SLOW_AFTER_MS) setSlow(true)
    if (elapsed >= PAYMENT_POLL_STOP_AFTER_MS) {
      setPollingStopped(true)
      return
    }
    timer.current = setTimeout(async () => {
      const current = await readStatus()
      if (!mounted.current || confirmedRef.current) return
      if (current && (isFinalStage(current.stage) || FORM_STAGES.has(current.stage))) return
      schedule()
    }, mobileMoneyPollDelay(elapsed))
  }, [readStatus])

  // First load: the figure, and where the payment stands (a page opened again resumes the same payment).
  useEffect(() => {
    mounted.current = true
    const tk = token()
    if (!tk) return
    void (async () => {
      try {
        const answer = await paymentService.getMobileMoneyQuote(tk, depositId)
        if (!mounted.current) return
        setInfo(answer)
        setQuote(answer.quote)
      } catch (e) {
        if (mounted.current) setError(e instanceof Error ? e.message : 'The amount could not be loaded.')
      } finally {
        if (mounted.current) setLoadingQuote(false)
      }
      const current = await readStatus()
      if (current && !isFinalStage(current.stage) && !FORM_STAGES.has(current.stage)) schedule()
    })()
    return () => {
      mounted.current = false
      stopPolling()
    }
  }, [depositId, readStatus, schedule])

  const send = async () => {
    if (sending || !quote) return
    setError(null)
    setNotice(null)
    if (!looksLikePhone(phone)) {
      setError(tr('payment.mm_phone_invalid', 'Enter a valid mobile money number.'))
      return
    }
    const tk = token()
    if (!tk) return
    setSending(true)
    setView((v) => ({ ...(v ?? {} as MobileMoneyView), stage: 'initiating' }))
    try {
      const answer = await paymentService.requestMobileMoney(tk, depositId, {
        phone, confirmed_total: quote.payer_total, confirmed_currency: quote.currency ?? '',
      })
      setView(answer.mobile_money)
      if (answer.is_confirmed) {
        await markConfirmed()
        return
      }
      if (!answer.sent && answer.mobile_money?.stage === 'awaiting_authorization') {
        setNotice(tr('payment.mm_already_sent', 'A request is already waiting on your phone. Approve it there.'))
      }
      pollStart.current = Date.now()
      setSlow(false)
      setPollingStopped(false)
      if (!isFinalStage(answer.mobile_money?.stage)) schedule()
    } catch (e) {
      if (e instanceof MobileMoneyRequestError && e.code === 'QUOTE_CHANGED' && e.quote) setQuote(e.quote)
      setError(e instanceof Error ? e.message : 'The payment request could not be sent.')
      // Nothing is assumed: where the payment really stands is read again.
      const current = await readStatus()
      if (!current) setView((v) => ({ ...(v ?? {} as MobileMoneyView), stage: 'awaiting_phone' }))
      if (current && !isFinalStage(current.stage) && !FORM_STAGES.has(current.stage)) schedule()
    } finally {
      if (mounted.current) setSending(false)
    }
  }

  const checkNow = async () => {
    setChecking(true)
    setError(null)
    const current = await readStatus()
    setChecking(false)
    if (current === null && !confirmedRef.current) {
      setNotice(tr('payment.mm_status_unavailable', 'The status could not be read right now. Nothing was changed.'))
    }
    if (current && !isFinalStage(current.stage) && !FORM_STAGES.has(current.stage) && pollingStopped) {
      pollStart.current = Date.now()
      setPollingStopped(false)
      schedule()
    }
  }

  const stage = confirmed ? 'successful' : (view?.stage ?? 'awaiting_phone')
  const showForm = !confirmed && (FORM_STAGES.has(stage) || stage === 'initiating')
  const countries = info?.countries ?? []
  const hosted = safeCheckoutUrl(checkoutUrl)
  const rate = quote?.pay_amount && priceAmount > 0 ? Number(quote.pay_amount) / priceAmount : null

  return (
    <div className="space-y-4" data-testid="mobile-money-step">
      {/* What is bought and what the phone will be asked */}
      <div className="rounded-xl border border-myhigh5-primary/20 bg-myhigh5-primary/5 p-4 dark:bg-myhigh5-primary/10">
        <div className="mb-2 flex items-center gap-2">
          <Smartphone className="h-5 w-5 text-myhigh5-primary" />
          <p className="text-sm font-medium text-gray-900 dark:text-white" data-testid="mm-method">{methodLabel}</p>
        </div>
        <dl className="grid grid-cols-2 gap-x-3 gap-y-1 text-xs text-gray-600 dark:text-gray-300">
          {countries.length > 0 && (
            <>
              <dt>{tr('payment.mm_country', 'Country')}</dt>
              <dd className="text-right">{countries.map(countryName).join(', ')}</dd>
            </>
          )}
          <dt>{tr('payment.mm_purchase_amount', 'Purchase amount')}</dt>
          <dd className="text-right" data-testid="mm-price">${priceAmount.toFixed(2)} {priceCurrency.toUpperCase()}</dd>
          {quote?.operator_fee && (
            <>
              <dt>{tr('payment.mm_operator_fee', 'Operator fee')}{quote.operator_fee_percent ? ` (${quote.operator_fee_percent}%)` : ''}</dt>
              <dd className="text-right">{formatAmount(quote.operator_fee, quote.currency)}</dd>
            </>
          )}
          {rate !== null && Number.isFinite(rate) && (
            <>
              <dt>{tr('payment.mm_rate', 'Exchange rate (approx.)')}</dt>
              <dd className="text-right">1 {priceCurrency.toUpperCase()} ≈ {formatAmount(rate.toFixed(2), quote?.currency)}</dd>
            </>
          )}
        </dl>
        <div className="mt-3 border-t border-myhigh5-primary/20 pt-2 text-center">
          <p className="text-xs text-gray-600 dark:text-gray-400">{tr('payment.mm_total', 'Total to approve on your phone')}</p>
          {loadingQuote ? (
            <Loader2 className="mx-auto h-5 w-5 animate-spin text-myhigh5-primary" />
          ) : (
            <p className="text-2xl font-bold text-myhigh5-primary" data-testid="mm-total">
              {quote ? formatAmount(view?.pay_amount || quote.payer_total, view?.pay_amount ? view.pay_currency : quote.currency)
                : tr('payment.mm_quote_unavailable', 'Shown by your operator')}
            </p>
          )}
          <p className="text-[11px] text-gray-500 dark:text-gray-400">
            {tr('payment.mm_total_note', 'Calculated by SoncoPay for this payment, operator fee included.')}
          </p>
        </div>
      </div>

      {/* The number (only while a request can be sent) */}
      {showForm && (
        <div className="space-y-2">
          <label htmlFor="mm-phone" className="block text-sm font-medium text-gray-700 dark:text-gray-300">
            {tr('payment.mm_phone_label', 'Mobile money number')}
          </label>
          <input
            id="mm-phone"
            data-testid="mm-phone"
            type="tel"
            inputMode="tel"
            autoComplete="tel"
            maxLength={32}
            value={phone}
            onChange={(e) => setPhone(e.target.value)}
            placeholder={info?.phone_example || info?.dial_code || '+'}
            className="w-full rounded-md border border-gray-300 bg-white p-2 text-base dark:border-gray-600 dark:bg-gray-900"
          />
          <p className="text-xs text-gray-500 dark:text-gray-400">
            {info?.dial_code
              ? `${tr('payment.mm_phone_hint', 'Your number with or without the country code')} (${info.dial_code}).`
              : tr('payment.mm_phone_hint_intl', 'Your number with its country code, e.g. +256 7XX XXX XXX.')}
          </p>
          <Button
            data-testid="mm-send"
            onClick={send}
            disabled={sending || !quote || !phone.trim()}
            className="w-full bg-myhigh5-primary hover:bg-myhigh5-primary/90"
          >
            {sending ? (
              <><Loader2 className="mr-2 h-4 w-4 animate-spin" />{tr('payment.mm_sending', 'Connecting to your payment provider…')}</>
            ) : quote ? (
              `${tr('payment.mm_send', 'Initiate payment')} · ${formatAmount(quote.payer_total, quote.currency)}`
            ) : (
              tr('payment.mm_send', 'Initiate payment')
            )}
          </Button>
        </div>
      )}

      {/* Where the payment stands */}
      {!confirmed && !showForm && (
        <div className="space-y-2 rounded-lg bg-blue-50 p-3 dark:bg-blue-900/20" role="status" data-testid="mm-status">
          <p className="text-sm font-medium text-blue-800 dark:text-blue-200">{mobileMoneyStageText(stage)}</p>
          {stage === 'awaiting_authorization' && (
            <p className="text-xs text-blue-700 dark:text-blue-300">
              {tr('payment.mm_check_phone', 'Check your mobile phone for a payment request')}
              {view?.phone_masked ? ` (${view.phone_masked})` : ''}
              {tr('payment.mm_check_phone_2', ' and authorize the transaction using your mobile money PIN.')}
            </p>
          )}
          {stage === 'awaiting_customer' && view?.operator_url && (
            <a href={view.operator_url} target="_blank" rel="noopener noreferrer"
              className="inline-flex items-center gap-1 text-xs font-medium text-blue-800 underline dark:text-blue-200">
              {tr('payment.mm_open_operator', 'Open the operator page')} <ExternalLink className="h-3 w-3" />
            </a>
          )}
          {slow && !isFinalStage(stage) && (
            <p className="text-xs text-amber-700 dark:text-amber-300" data-testid="mm-slow">{tr('payment.slow', PAYMENT_SLOW_TEXT)}</p>
          )}
        </div>
      )}
      {!confirmed && FORM_STAGES.has(stage) && stage === 'declined' && (
        <p className="text-xs text-amber-700 dark:text-amber-300" data-testid="mm-declined">{mobileMoneyStageText('declined')}</p>
      )}
      {confirmed && (
        <div className="flex items-center gap-2 rounded-lg bg-green-50 p-3 dark:bg-green-900/20" role="status">
          <CheckCircle2 className="h-4 w-4 text-green-600" />
          <p className="text-sm text-green-800 dark:text-green-200">{mobileMoneyStageText('successful')}</p>
        </div>
      )}

      <p className="text-center text-xs font-medium text-gray-700 dark:text-gray-300" data-testid="mm-pin-notice">
        {tr('payment.mm_pin_notice', MOBILE_MONEY_PIN_NOTICE)}
      </p>

      {notice && <p className="text-xs text-gray-600 dark:text-gray-400" role="status">{notice}</p>}
      {error && (
        <div className="flex items-start gap-2 rounded-lg bg-red-50 p-3 dark:bg-red-900/20" role="alert">
          <AlertCircle className="mt-0.5 h-4 w-4 flex-shrink-0 text-red-500" />
          <p className="text-sm text-red-700 dark:text-red-300" data-testid="mm-error">{error}</p>
        </div>
      )}

      <div className="break-all px-2 text-center text-xs text-gray-500 dark:text-gray-400">
        {tr('payment.order_id', 'Reference')}: {orderId}
      </div>

      {!confirmed && !showForm && !isFinalStage(stage) && (
        <Button onClick={checkNow} disabled={checking} variant="outline" className="w-full" data-testid="mm-check">
          {checking ? <><Loader2 className="mr-2 h-4 w-4 animate-spin" />{tr('payment.checking', 'Checking...')}</>
            : tr('payment.check_status', 'Check status')}
        </Button>
      )}

      {!confirmed && showForm && hosted && (
        <p className="text-center text-xs text-gray-500 dark:text-gray-400">
          {tr('payment.mm_hosted_alt', 'Prefer the secure SoncoPay page?')}{' '}
          <a href={hosted} target="_blank" rel="noopener noreferrer" className="underline" data-testid="mm-hosted">
            {tr('payment.mm_hosted_link', 'Pay there instead')}
          </a>
        </p>
      )}
    </div>
  )
}

export default MobileMoneyPayment
