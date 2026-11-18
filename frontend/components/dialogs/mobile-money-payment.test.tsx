import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const { service, ErrorClass } = vi.hoisted(() => {
  class ErrorClass extends Error {
    code: string
    status: number
    quote: unknown
    constructor(message: string, code: string, status: number, quote: unknown = null) {
      super(message)
      this.code = code
      this.status = status
      this.quote = quote
    }
  }
  return {
    ErrorClass,
    service: { getMobileMoneyQuote: vi.fn(), requestMobileMoney: vi.fn(), getPaymentStatus: vi.fn() },
  }
})
vi.mock('@/services/payment-service', () => ({ paymentService: service, MobileMoneyRequestError: ErrorClass }))

import { MobileMoneyPayment } from './mobile-money-payment'

const QUOTE = { currency: 'UGX', payer_total: '37500', pay_amount: '36950', operator_fee: '550',
                operator_fee_percent: '1.5', service_fee: '0.10', expires_at: null }
const INFO = { deposit_id: 7, order_id: 'mh5-idem-x', payment_method: 'mm:airtel_ug', payment_method_label: 'Airtel Money (UG)',
               price_amount: '10.00', price_currency: 'USD', countries: ['UG'], dial_code: '+256',
               phone_example: '+256 7XX XXX XXX', quote: QUOTE }
const pending = (stage: string, extra: Record<string, unknown> = {}) => ({
  deposit_id: 7, status: 'pending', payment_status: 'new', is_confirmed: false, price_amount: 10, price_currency: 'usd',
  mobile_money: { stage, action: null, phone_masked: null, pay_amount: null, pay_currency: null, operator: null,
                  operator_url: null, last_error: null, expires_at: null, ...extra } })

function show(onConfirmed = vi.fn()) {
  render(<MobileMoneyPayment depositId={7} orderId="mh5-idem-x" priceAmount={10} priceCurrency="usd"
    methodLabel="Airtel Money (UG)" checkoutUrl="https://soncopay.com/pay/pay_1" onConfirmed={onConfirmed} />)
  return onConfirmed
}

beforeEach(() => {
  localStorage.setItem('access_token', 'synthetic-token')
  for (const fn of Object.values(service)) fn.mockReset()
  service.getMobileMoneyQuote.mockResolvedValue(INFO)
  service.getPaymentStatus.mockResolvedValue(pending('awaiting_phone'))
})
afterEach(() => {
  vi.useRealTimers()
  localStorage.clear()
})

describe('MobileMoneyPayment', () => {
  it('shows the amount in the operator currency, the fee, the country and a Ugandan example before anything is sent', async () => {
    show()
    expect(await screen.findByTestId('mm-total')).toHaveTextContent('37,500 UGX')
    expect(screen.getByText('Uganda')).toBeInTheDocument()
    expect(screen.getByText('550 UGX')).toBeInTheDocument()
    expect(screen.getByTestId('mm-price')).toHaveTextContent('$10.00 USD')
    expect(screen.getByTestId('mm-phone')).toHaveAttribute('placeholder', '+256 7XX XXX XXX')
    expect(screen.getByTestId('mm-send')).toHaveTextContent('Initiate payment · 37,500 UGX')
    expect(screen.queryByText(/address/i)).toBeNull()
    expect(screen.queryByText(/blockchain|deposit address|copy/i)).toBeNull()
    expect(service.requestMobileMoney).not.toHaveBeenCalled()
  })

  it('refuses an obviously wrong number without calling the server', async () => {
    show()
    await screen.findByTestId('mm-total')
    fireEvent.change(screen.getByTestId('mm-phone'), { target: { value: '12ab' } })
    fireEvent.click(screen.getByTestId('mm-send'))
    expect(await screen.findByTestId('mm-error')).toHaveTextContent('Enter a valid mobile money number.')
    expect(service.requestMobileMoney).not.toHaveBeenCalled()
  })

  it('sends the confirmed amount once, then tells the member to approve on the phone (masked number)', async () => {
    service.requestMobileMoney.mockResolvedValue({
      ...pending('awaiting_authorization', { phone_masked: '+256 ••••• 123', pay_amount: '37500', pay_currency: 'UGX' }),
      sent: true })
    service.getPaymentStatus.mockResolvedValueOnce(pending('awaiting_phone'))
      .mockResolvedValue(pending('awaiting_authorization', { phone_masked: '+256 ••••• 123' }))
    show()
    await screen.findByTestId('mm-total')
    fireEvent.change(screen.getByTestId('mm-phone'), { target: { value: '0700 000 123' } })
    fireEvent.click(screen.getByTestId('mm-send'))
    const status = await screen.findByTestId('mm-status')
    expect(status).toHaveTextContent('Check your phone to authorize the payment')
    expect(status).toHaveTextContent('+256 ••••• 123')
    expect(service.requestMobileMoney).toHaveBeenCalledTimes(1)
    expect(service.requestMobileMoney.mock.calls[0][2]).toEqual(
      { phone: '0700 000 123', confirmed_total: '37500', confirmed_currency: 'UGX' })
    expect(screen.queryByTestId('mm-phone')).toBeNull()                       // no second request from this page
    expect(screen.queryByTestId('mm-hosted')).toBeNull()
  })

  it('shows the new amount when it changed and asks again', async () => {
    service.requestMobileMoney.mockRejectedValue(new ErrorClass('The amount to pay has changed.', 'QUOTE_CHANGED', 409,
      { ...QUOTE, payer_total: '38000' }))
    show()
    await screen.findByTestId('mm-total')
    fireEvent.change(screen.getByTestId('mm-phone'), { target: { value: '+256700000123' } })
    fireEvent.click(screen.getByTestId('mm-send'))
    expect(await screen.findByTestId('mm-error')).toHaveTextContent('The amount to pay has changed.')
    await waitFor(() => expect(screen.getByTestId('mm-total')).toHaveTextContent('38,000 UGX'))
    expect(screen.getByTestId('mm-send')).toHaveTextContent('38,000 UGX')
  })

  it('resumes a request already waiting on the phone after a refresh, and confirms when SoncoPay says paid', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    service.getPaymentStatus.mockResolvedValueOnce(pending('awaiting_authorization', { phone_masked: '+256 ••••• 123' }))
      .mockResolvedValue({ ...pending('successful'), status: 'validated', is_confirmed: true })
    const onConfirmed = show()
    expect(await screen.findByTestId('mm-status')).toHaveTextContent('Check your phone')
    await act(async () => { await vi.advanceTimersByTimeAsync(5_100) })
    await waitFor(() => expect(onConfirmed).toHaveBeenCalledTimes(1))
  })

  it('lets the member send a new request after a decline', async () => {
    service.getPaymentStatus.mockResolvedValue(pending('declined', { last_error: 'declined_by_payer' }))
    show()
    expect(await screen.findByTestId('mm-declined')).toHaveTextContent('Nothing was charged')
    expect(screen.getByTestId('mm-phone')).toBeInTheDocument()
  })

  it('says so when the payment takes long, keeps it, and never declares it failed', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    service.getPaymentStatus.mockResolvedValue(pending('awaiting_authorization'))
    show()
    await screen.findByTestId('mm-status')
    await act(async () => { await vi.advanceTimersByTimeAsync(11 * 60_000) })
    expect(await screen.findByTestId('mm-slow')).toHaveTextContent('has not yet been confirmed')
    expect(screen.getByTestId('mm-status')).not.toHaveTextContent(/failed/i)
    expect(screen.getByTestId('mm-check')).toBeEnabled()
  })
})
