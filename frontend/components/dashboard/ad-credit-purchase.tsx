'use client'

import { useState } from 'react'
import api from '@/lib/api'
import { PayWithEarnings } from '@/components/wallet/pay-with-earnings'
import { errorDetail, newClientKey } from './ad-api'
import type { AdText } from './ad-text'

const MAX_UNITS = 10000

/** Buy advertiser credit (1 unit = 1.00 USD) with MyHigh5's existing checkout (product advertising_credit)
 * or with earnings. The server prices the order and refuses it while advertising funding is closed. One
 * idempotency key per confirmation, so a double click or a retry after a lost answer never creates a second
 * order. Credit arrives only when the payment provider confirms the payment. */
export function AdCreditPurchase({ tx, suggested, fundingOpen, onPaid }: {
  tx: AdText
  suggested?: string | null
  fundingOpen: boolean
  onPaid: () => void
}) {
  const initial = suggested && Number(suggested) > 0 ? String(Math.ceil(Number(suggested))) : '10'
  const [units, setUnits] = useState(initial)
  const [reviewing, setReviewing] = useState(false)
  const [key, setKey] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [link, setLink] = useState<string | null>(null)
  const n = Number(units)
  const valid = Number.isInteger(n) && n >= 1 && n <= MAX_UNITS

  if (!fundingOpen) {
    return <p data-testid="credit-closed" className="text-xs text-gray-500">{tx('credit.closed')}</p>
  }

  const checkout = async () => {
    if (!valid || busy) return
    setBusy(true)
    setError('')
    try {
      const res = await api.post('/api/v1/payments/create',
        { product_code: 'advertising_credit', quantity: n, amount: n.toFixed(2), currency: 'usd' },
        { headers: { 'Idempotency-Key': key } })
      if (res.status >= 400) throw { response: res }
      const url = res.data?.checkout_url || res.data?.invoice_url || null
      setLink(url)
      if (url) window.location.assign(url)
    } catch (e) {
      setError(errorDetail(e))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div data-testid="ad-credit-purchase" className="space-y-2 rounded-lg border border-gray-200 p-3 text-sm dark:border-gray-700">
      <p className="font-medium">{tx('credit.title')}</p>
      <label className="block text-xs">{tx('credit.amount_label')}
        <input inputMode="numeric" value={units} aria-label={tx('credit.amount_label')}
          onChange={(e) => { setUnits(e.target.value.replace(/[^0-9]/g, '').slice(0, 5)); setReviewing(false) }}
          className="mt-1 block w-32 rounded border px-2 py-1 dark:bg-gray-900" />
      </label>
      {!valid ? <p className="text-xs text-red-600">{tx('credit.amount_invalid', { max: MAX_UNITS })}</p> : null}
      {!reviewing ? (
        <button type="button" className="rounded border px-3 py-1.5 disabled:opacity-50" disabled={!valid}
          onClick={() => { setKey(newClientKey('adcredit')); setReviewing(true) }}>{tx('credit.review')}</button>
      ) : (
        <div className="space-y-2 rounded bg-gray-50 p-2 text-xs dark:bg-gray-900">
          <p>{tx('credit.confirm_line', { units: n, total: n.toFixed(2) })}</p>
          <p className="text-gray-500">{tx('credit.confirm_note')}</p>
          <div className="flex flex-wrap items-center gap-2">
            <button type="button" className="rounded bg-blue-600 px-3 py-1.5 text-white disabled:opacity-50" disabled={busy}
              onClick={checkout}>{busy ? tx('credit.opening') : tx('credit.pay_checkout')}</button>
            <button type="button" className="rounded border px-3 py-1.5" onClick={() => setReviewing(false)}>{tx('common.cancel')}</button>
          </div>
          <PayWithEarnings productCode="advertising_credit" quantity={n} onPaid={() => { setReviewing(false); onPaid() }} />
        </div>
      )}
      {link ? <a href={link} className="text-xs text-blue-600 underline">{tx('credit.continue_payment')}</a> : null}
      {error ? <p role="alert" className="text-xs text-red-600">{error}</p> : null}
    </div>
  )
}
