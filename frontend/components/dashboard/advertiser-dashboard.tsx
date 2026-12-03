'use client'

import { useCallback, useEffect, useState } from 'react'
import api from '@/lib/api'
import { AdPlacementPreviews } from '@/components/ads/ad-creative-card'
import { MissedEarnings } from '@/components/dashboard/missed-earnings'
import { call, errorDetail, type Json, newClientKey } from './ad-api'
import { CampaignWizard, STEPS, type Step } from './ad-campaign-wizard'
import { AdCreditPurchase } from './ad-credit-purchase'
import { CreativeEditor } from './ad-creative-editor'
import { useAdText, type AdText } from './ad-text'

/** Theoretical maximum of billable impressions for a budget at a CPM (never a delivery promise). */
export function estimateImpressions(budget: string | number, cpm: string | number | null | undefined): number | null {
  const b = Number(budget)
  const c = Number(cpm)
  if (!Number.isFinite(b) || !Number.isFinite(c) || b <= 0 || c <= 0) return null
  // cents x 1000 x 100 / (CPM in 1/10000 USD): exact for prices with up to 4 decimals
  return Math.floor((Math.round(b * 100) * 100000) / Math.round(c * 10000))
}

/** Placement previews of a creative (same markup as the live slot; renders only, never records an event). */
export function AdPreview({ creative, placements }: { creative: Json; placements?: string[] }) {
  return <AdPlacementPreviews creative={creative} placements={placements} />
}

const STATUS_TONE: Record<string, string> = {
  ACTIVE: 'bg-green-100 text-green-800 dark:bg-green-900/40 dark:text-green-200',
  SCHEDULED: 'bg-blue-100 text-blue-800 dark:bg-blue-900/40 dark:text-blue-200',
  SUBMITTED: 'bg-indigo-100 text-indigo-800 dark:bg-indigo-900/40 dark:text-indigo-200',
  CHANGES_REQUIRED: 'bg-amber-100 text-amber-800 dark:bg-amber-900/40 dark:text-amber-200',
  AWAITING_FUNDS: 'bg-amber-100 text-amber-800 dark:bg-amber-900/40 dark:text-amber-200',
  REJECTED: 'bg-red-100 text-red-800 dark:bg-red-900/40 dark:text-red-200',
  PAUSED: 'bg-gray-200 text-gray-800 dark:bg-gray-700 dark:text-gray-100',
}

export function StatusBadge({ c, tx, testId = true }: { c: Json; tx: AdText; testId?: boolean }) {
  const code = c.display_status || c.status
  return (
    <span data-testid={testId ? `campaign-status-${c.id}` : undefined} className={`rounded-full px-2 py-0.5 text-xs font-medium ${STATUS_TONE[code] || 'bg-gray-100 dark:bg-gray-700'}`}>
      {tx(`status.${code}`)}
    </span>
  )
}

function Analytics({ c, tx }: { c: Json; tx: AdText }) {
  const rows: [string, string][] = [
    [tx('report.budget'), `${c.budget_total} USD`], [tx('report.funded'), tx(`funding.${c.funding}`)],
    [tx('report.spent'), `${c.spent} USD`], [tx('report.remaining'), `${c.remaining_budget} USD`],
    [tx('report.valid_impressions'), String(c.valid_impressions ?? 0)], [tx('report.clicks'), String(c.clicks ?? 0)],
    [tx('report.ctr'), c.ctr_percent != null ? `${c.ctr_percent}%` : '—'],
    [tx('report.cpc'), c.avg_cost_per_click != null ? `${c.avg_cost_per_click} USD` : '—'],
    [tx('report.ecpm'), c.effective_cpm != null ? `${c.effective_cpm} USD` : '—'],
    [tx('report.invalid'), String(c.invalid_events ?? 0)], [tx('report.progress'), `${c.delivery_progress_percent ?? '0.0'}%`],
    [tx('report.est_remaining'), c.estimated_remaining_impressions != null
      ? `${c.estimated_remaining_impressions.toLocaleString('en-US')} (${tx('report.estimate')})` : '—'],
  ]
  return (
    <div data-testid={`campaign-analytics-${c.id}`} className="space-y-2">
      <dl className="grid grid-cols-2 gap-x-4 gap-y-1 sm:grid-cols-4">
        {rows.map(([k, v]) => (<div key={k}><dt className="text-xs text-gray-500">{k}</dt><dd>{v}</dd></div>))}
      </dl>
      {(c.by_placement || []).length ? (
        <p className="text-xs text-gray-500">{tx('report.by_placement')}: {(c.by_placement || []).map((r: Json) =>
          `${tx(`placements.${r.key}`)}: ${r.valid_impressions} (${r.spend} USD)`).join(' · ')}</p>
      ) : null}
      <p className="text-xs text-gray-500">{tx('report.actual_note')}</p>
    </div>
  )
}

function DailyReport({ campaignId, tx }: { campaignId: number; tx: AdText }) {
  const [report, setReport] = useState<Json | null>(null)
  const [error, setError] = useState('')
  const [from, setFrom] = useState('')
  const [to, setTo] = useState('')
  useEffect(() => {
    call('get', `/advertiser/campaigns/${campaignId}/daily-report`).then(setReport).catch((e) => setError(errorDetail(e)))
  }, [campaignId])
  const inRange = (day: string) => (!from || day >= from) && (!to || day <= to)
  const exportCsv = async () => {
    try {
      const q = new URLSearchParams()
      if (from) q.set('date_from', from)
      if (to) q.set('date_to', to)
      const res = await api.request({ method: 'get', url: `/api/v1/advertising/advertiser/campaigns/${campaignId}/report.csv?${q}`, responseType: 'blob' })
      if (res.status >= 400) throw { response: res }
      const href = URL.createObjectURL(res.data as Blob)
      const a = document.createElement('a')
      a.href = href
      a.download = `campaign-${campaignId}-report.csv`
      a.click()
      URL.revokeObjectURL(href)
    } catch (e) {
      setError(errorDetail(e))
    }
  }
  if (!report) return <p className="text-xs text-gray-500">{error || tx('common.loading')}</p>
  const daily = (report.daily || []).filter((d: Json) => inRange(d.day))
  return (
    <div data-testid={`daily-report-${campaignId}`} className="space-y-2 overflow-x-auto text-xs">
      <div className="flex flex-wrap items-end gap-2">
        <label>{tx('report.from')}<input type="date" value={from} onChange={(e) => setFrom(e.target.value)} className="ml-1 rounded border px-1 dark:bg-gray-900" /></label>
        <label>{tx('report.to')}<input type="date" value={to} onChange={(e) => setTo(e.target.value)} className="ml-1 rounded border px-1 dark:bg-gray-900" /></label>
        <button type="button" className="rounded border px-2 py-1" onClick={exportCsv}>{tx('report.export_csv')}</button>
      </div>
      {daily.length === 0 ? <p className="text-gray-500">{tx('report.no_activity')}</p> : (
        <table className="w-full">
          <thead className="text-left text-gray-500"><tr>{['day', 'spend', 'charged_events', 'recognized']
            .map((h) => <th key={h} className="pr-3">{tx(`report.col_${h}`)}</th>)}</tr></thead>
          <tbody>{daily.map((d: Json) => (
            <tr key={d.day} className="border-t border-gray-100 dark:border-gray-700">
              <td className="pr-3">{d.day}</td><td className="pr-3">{d.spend} USD</td><td className="pr-3">{d.charged_events}</td>
              <td className="pr-3">{d.recognized ? tx('common.yes') : tx('report.pending')}</td>
            </tr>))}</tbody>
        </table>
      )}
      {(report.adjustments || []).length ? (
        <p>{tx('report.adjustments')}: {(report.adjustments || []).map((a: Json) => `${a.day} ${a.billing_metric} ×${a.events} (−${a.reversed})`).join(' · ')}</p>
      ) : null}
      <p data-testid={`reconciliation-${campaignId}`} className={report.reconciliation?.ok ? 'text-green-700' : 'text-red-600'}>
        {report.reconciliation?.ok ? tx('report.reconciled') : tx('report.not_reconciled')}: {report.reconciliation?.campaign_spent} = {report.reconciliation?.sum_of_days}</p>
      {error ? <p role="alert" className="text-red-600">{error}</p> : null}
    </div>
  )
}

function readLocation(): { campaign: number | null; step: Step | undefined; isNew: boolean } {
  if (typeof window === 'undefined') return { campaign: null, step: undefined, isNew: false }
  const q = new URLSearchParams(window.location.search)
  const id = Number(q.get('campaign'))
  const step = q.get('step') as Step | null
  return { campaign: Number.isInteger(id) && id > 0 ? id : null, step: step && STEPS.includes(step) ? step : undefined, isNew: q.get('new') === '1' }
}

function writeLocation(params: Record<string, string | number | null>) {
  if (typeof window === 'undefined') return
  const q = new URLSearchParams()
  for (const [k, v] of Object.entries(params)) if (v !== null && v !== '') q.set(k, String(v))
  const url = `${window.location.pathname}${q.toString() ? `?${q}` : ''}`
  window.history.replaceState(window.history.state, '', url)
}

type Mode = { kind: 'list' } | { kind: 'wizard'; campaignId: number | null; step?: Step }

export function AdvertiserDashboard() {
  const tx = useAdText()
  const [data, setData] = useState<Json | null>(null)
  const [catalog, setCatalog] = useState<Json | null>(null)
  const [message, setMessage] = useState('')
  const [error, setError] = useState('')
  const [mode, setMode] = useState<Mode>(() => {
    const loc = readLocation()
    return loc.campaign ? { kind: 'wizard', campaignId: loc.campaign, step: loc.step } : loc.isNew ? { kind: 'wizard', campaignId: null } : { kind: 'list' }
  })
  const [open, setOpen] = useState<Record<number, string>>({})
  const [confirm, setConfirm] = useState<{ id: number; action: string } | null>(null)
  const [busy, setBusy] = useState(false)

  const load = useCallback(async () => {
    try {
      const [overview, cat] = await Promise.all([call('get', '/advertiser/overview'), call('get', '/advertiser/catalog')])
      setData(overview)
      setCatalog(cat)
      setError('')
    } catch (e) {
      setError(errorDetail(e))
    }
  }, [])
  useEffect(() => {
    load()
  }, [load])

  const run = async (fn: () => Promise<unknown>, ok: string) => {
    if (busy) return
    setBusy(true)
    setMessage('')
    setError('')
    try {
      await fn()
      setMessage(ok)
      await load()
    } catch (e) {
      setError(errorDetail(e))
    } finally {
      setBusy(false)
      setConfirm(null)
    }
  }

  const openWizard = (campaignId: number | null, step?: Step) => {
    setMessage('')
    setMode({ kind: 'wizard', campaignId, step })
    writeLocation(campaignId ? { campaign: campaignId, step: step || null } : { new: 1 })
  }
  const exitWizard = (msg?: string) => {
    setMode({ kind: 'list' })
    writeLocation({})
    if (msg) setMessage(msg)
    load()
  }

  if (!data || !catalog) {
    return (
      <div className="space-y-2 text-sm">
        <p className="text-gray-500" role="status">{error || tx('common.loading')}</p>
        {error ? <button type="button" className="rounded border px-3 py-1.5" onClick={load}>{tx('common.retry')}</button> : null}
      </div>
    )
  }
  const pending = data.pricing_state !== 'CONFIGURED'
  const fundingOpen = !!data.funding_enabled && !pending

  if (mode.kind === 'wizard') {
    return (
      <CampaignWizard key={mode.campaignId ?? 'new'} campaignId={mode.campaignId} initialStep={mode.step} catalog={catalog} overview={data}
        onExit={exitWizard} onChanged={load} onNavigate={(id, step) => writeLocation({ campaign: id, step })} />
    )
  }

  const campaigns: Json[] = data.campaigns || []
  const drafts = campaigns.filter((c) => ['DRAFT', 'CHANGES_REQUESTED'].includes(c.status))
  const ConfirmBar = ({ c, action, label, okText }: { c: Json; action: string; label: string; okText: string }) =>
    confirm?.id === c.id && confirm.action === action ? (
      <span className="flex flex-wrap items-center gap-2 rounded bg-amber-50 px-2 py-1 text-xs dark:bg-amber-950/30">
        {tx(`confirm.${action}`)}
        <button type="button" className="rounded bg-red-600 px-2 py-1 text-white" disabled={busy}
          onClick={() => run(() => call('post', `/advertiser/campaigns/${c.id}/${action}`), okText)}>{tx('common.confirm')}</button>
        <button type="button" className="rounded border px-2 py-1" onClick={() => setConfirm(null)}>{tx('common.cancel')}</button>
      </span>
    ) : (
      <button type="button" className="rounded border px-2 py-1" onClick={() => setConfirm({ id: c.id, action })}>{label}</button>
    )

  return (
    <div className="space-y-6">
      {message ? <p role="status" className="rounded bg-green-50 p-2 text-sm text-green-800 dark:bg-green-950/30 dark:text-green-200">{message}</p> : null}
      {error ? <p role="alert" className="rounded bg-red-50 p-2 text-sm text-red-700 dark:bg-red-950/30 dark:text-red-300">{error}</p> : null}
      {pending ? (
        <p className="rounded border border-amber-300 bg-amber-50 p-3 text-sm text-amber-800 dark:bg-amber-950/30 dark:text-amber-200">{tx('dashboard.pricing_pending')}</p>
      ) : (
        <p data-testid="ad-price" className="text-sm text-gray-600 dark:text-gray-300">
          {tx('dashboard.price_line', { cpm: data.cpm_rate_usd, min: data.min_campaign_budget_usd ?? '—' })}</p>
      )}
      {!data.campaigns_enabled ? (
        <p data-testid="ad-not-open" className="rounded border border-gray-300 bg-gray-50 p-3 text-sm text-gray-700 dark:bg-gray-900 dark:text-gray-300">{tx('dashboard.not_open')}</p>
      ) : null}

      <div className="grid gap-3 sm:grid-cols-3">
        <div className="rounded-xl border p-3 dark:border-gray-700"><p className="text-xs text-gray-500">{tx('dashboard.available_credit')}</p>
          <p className="text-xl font-semibold">{data.available_credit} USD</p></div>
        <div className="rounded-xl border p-3 dark:border-gray-700"><p className="text-xs text-gray-500">{tx('dashboard.in_campaigns')}</p>
          <p className="text-xl font-semibold">{data.credit_in_campaigns} USD</p></div>
        <div className="rounded-xl border p-3 text-xs text-gray-600 dark:border-gray-700 dark:text-gray-300">{tx('dashboard.refund_policy')}</div>
      </div>
      <AdCreditPurchase tx={tx} fundingOpen={fundingOpen} onPaid={load} />

      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="text-lg font-semibold">{tx('dashboard.your_campaigns')}</h2>
        <button type="button" data-testid="create-campaign" className="rounded bg-blue-600 px-4 py-2 text-sm font-medium text-white"
          onClick={() => openWizard(null)}>{tx('dashboard.create')}</button>
      </div>

      {drafts.length ? (
        <div data-testid="resume-drafts" className="rounded-lg border border-blue-200 bg-blue-50 p-3 text-sm dark:border-blue-900 dark:bg-blue-950/30">
          <p className="font-medium">{tx('dashboard.unfinished')}</p>
          <ul className="mt-1 space-y-1">
            {drafts.map((c) => (
              <li key={c.id} className="flex flex-wrap items-center gap-2">
                <span>{c.name}</span><StatusBadge c={c} tx={tx} testId={false} />
                <button type="button" className="rounded bg-blue-600 px-2 py-1 text-xs text-white" onClick={() => openWizard(c.id)}>{tx('dashboard.continue')}</button>
              </li>))}
          </ul>
        </div>
      ) : null}

      {campaigns.length === 0 ? (
        <div data-testid="empty-campaigns" className="rounded-xl border border-dashed border-gray-300 p-6 text-center text-sm dark:border-gray-600">
          <p className="font-medium">{tx('dashboard.empty_title')}</p>
          <p className="mt-1 text-gray-500">{tx('dashboard.empty_text')}</p>
          <button type="button" className="mt-3 rounded bg-blue-600 px-4 py-2 text-white" onClick={() => openWizard(null)}>{tx('dashboard.create')}</button>
        </div>
      ) : null}

      {campaigns.map((c) => {
        const editable = ['DRAFT', 'CHANGES_REQUESTED'].includes(c.status)
        const serving = ['ACTIVE', 'PAUSED'].includes(c.status)
        const closed = ['COMPLETED', 'REJECTED', 'CANCELLED'].includes(c.status)
        const schedule: Json = c.schedule || {}
        const panel = open[c.id] || ''
        const toggle = (name: string) => setOpen({ ...open, [c.id]: panel === name ? '' : name })
        return (
          <section key={c.id} data-testid={`campaign-${c.id}`}
            className="space-y-3 rounded-xl border border-gray-200 bg-white p-4 text-sm dark:border-gray-700 dark:bg-gray-800">
            <div className="flex flex-wrap items-center gap-2">
              <h3 className="font-semibold">{c.name}</h3>
              <StatusBadge c={c} tx={tx} />
              <span className="text-xs text-gray-500">{tx(`funding.${c.funding}`)}</span>
            </div>
            <p>{tx('dashboard.card_line', { budget: c.budget_total, spent: c.spent, remaining: c.remaining_budget })}
              {c.daily_cap ? ` · ${tx('dashboard.card_daily', { daily: c.daily_cap })}` : ''}</p>
            <p data-testid={`campaign-schedule-${c.id}`} className="text-xs text-gray-500">
              {schedule.starts_after_approval ? tx('budget.start_after_approval') : tx('dashboard.starts', { at: (schedule.start_at_local || '—').slice(0, 16).replace('T', ' ') })}
              {' · '}{tx('dashboard.ends', { at: (schedule.end_at_local || '—').slice(0, 16).replace('T', ' '), tz: schedule.timezone || 'UTC' })}</p>
            {c.review_note || (c.review_issues || []).length ? (
              <div data-testid={`campaign-note-${c.id}`} className={c.status === 'CHANGES_REQUESTED' || c.status === 'REJECTED'
                ? 'text-amber-700 dark:text-amber-400' : 'text-gray-500'}>
                {c.review_note ? <p>{tx('dashboard.review_note', { note: c.review_note })}</p> : null}
                {(c.review_issues || []).map((i: Json, n: number) => <p key={n}>{tx(`issue_categories.${i.category}`)}: {i.note || tx('wizard.needs_changes')}</p>)}
              </div>
            ) : null}
            {(c.non_delivery_reasons || []).length ? (
              <ul data-testid={`not-serving-${c.id}`} className="list-disc pl-5 text-xs text-amber-700 dark:text-amber-400">
                {(c.non_delivery_reasons || []).map((r: Json) => <li key={r.code}>{tx('dashboard.not_serving', { reason: r.message })}</li>)}
              </ul>
            ) : null}

            <div className="flex flex-wrap gap-2">
              {editable ? <button type="button" className="rounded bg-blue-600 px-3 py-1 text-white" onClick={() => openWizard(c.id)}>
                {c.status === 'CHANGES_REQUESTED' ? tx('dashboard.fix_resubmit') : tx('dashboard.continue')}</button> : null}
              {!editable ? <button type="button" className="rounded border px-2 py-1" onClick={() => openWizard(c.id, 'preview')}>{tx('dashboard.view_details')}</button> : null}
              <button type="button" className="rounded border px-2 py-1" onClick={() => toggle('report')}>{panel === 'report' ? tx('dashboard.hide_report') : tx('dashboard.show_report')}</button>
              {serving ? <button type="button" className="rounded border px-2 py-1" onClick={() => toggle('edit')}>{tx('dashboard.edit_live_ad')}</button> : null}
              <button type="button" className="rounded border px-2 py-1" disabled={busy}
                onClick={() => run(async () => {
                  const copy = await call('post', `/advertiser/campaigns/${c.id}/duplicate`, { client_key: newClientKey('dup') })
                  openWizard(copy.id)
                }, tx('dashboard.duplicated'))}>{tx('dashboard.duplicate')}</button>
              {c.status === 'ACTIVE' ? <button type="button" className="rounded border px-2 py-1" disabled={busy}
                onClick={() => run(() => call('post', `/advertiser/campaigns/${c.id}/pause`), tx('dashboard.paused'))}>{tx('dashboard.pause')}</button> : null}
              {c.status === 'PAUSED' ? <button type="button" className="rounded border px-2 py-1" disabled={busy}
                onClick={() => run(() => call('post', `/advertiser/campaigns/${c.id}/resume`), tx('dashboard.resumed'))}>{tx('dashboard.resume')}</button> : null}
              {['DRAFT', 'CHANGES_REQUESTED', 'PENDING_REVIEW'].includes(c.status)
                ? <ConfirmBar c={c} action="cancel" label={tx('dashboard.cancel')} okText={tx('dashboard.cancelled')} /> : null}
              {serving ? <ConfirmBar c={c} action="complete" label={tx('dashboard.end')} okText={tx('dashboard.ended')} /> : null}
            </div>

            {panel === 'report' ? (<div className="space-y-3 border-t border-gray-100 pt-3 dark:border-gray-700"><Analytics c={c} tx={tx} /><DailyReport campaignId={c.id} tx={tx} /></div>) : null}
            {panel === 'edit' && !closed ? (
              <div className="space-y-2 border-t border-gray-100 pt-3 dark:border-gray-700">
                <p className="text-xs text-gray-500">{tx('dashboard.live_edit_note')}</p>
                {(c.creatives || []).filter((cr: Json) => cr.review_status !== 'ARCHIVED').map((cr: Json) => (
                  <CreativeEditor key={`${cr.id}-${cr.review_status}`} campaignId={c.id} creative={cr} placements={c.placements}
                    onSaved={(msg) => { setMessage(msg); load() }} />))}
              </div>
            ) : null}
          </section>
        )
      })}
    </div>
  )
}

function DailyEarnings() {
  const [rows, setRows] = useState<Json[] | null>(null)
  useEffect(() => {
    call('get', '/earnings/daily').then((r) => setRows(r.days || [])).catch(() => setRows([]))
  }, [])
  if (rows == null) return null
  return (
    <section data-testid="daily-earnings" className="overflow-x-auto rounded-xl border border-gray-200 p-4 dark:border-gray-700">
      <h2 className="mb-1 font-semibold">Daily estimates (not withdrawable)</h2>
      <p className="mb-2 text-xs text-gray-500">Estimated from valid MyHigh5 ads on your contest-entry pages at the entry&apos;s
        original rate. Google AdSense days show activity only until Google finalizes and pays the month.</p>
      {rows.length === 0 ? <p className="text-sm text-gray-500">No advertising activity in the last 31 days.</p> : (
        <table className="w-full text-xs sm:text-sm">
          <thead className="text-left text-gray-500"><tr>
            {['Day (UTC)', 'Role', 'Entry', 'Source', 'Rate', 'Valid impressions', 'Estimate', 'Status'].map((h) =>
              <th key={h} className="whitespace-nowrap py-1 pr-3">{h}</th>)}</tr></thead>
          <tbody>
            {rows.map((r, i) => (
              <tr key={i} className="border-t border-gray-100 dark:border-gray-700">
                <td className="pr-3">{r.day}</td><td className="pr-3">{r.role === 'CREATIVE' ? 'Creative' : 'Direct sponsor'}</td>
                <td className="pr-3">#{r.contest_entry_id}</td><td className="pr-3">{r.source === 'MYHIGH5' ? 'MyHigh5 ads' : 'Google AdSense'}</td>
                <td className="pr-3">{r.rate ? `${(Number(r.rate) * 100).toFixed(0)}%` : '—'}</td><td className="pr-3">{r.valid_impressions}</td>
                <td className="pr-3">{r.estimated_amount ? `${r.estimated_amount} USD` : '—'}</td>
                <td className="pr-3">{r.status === 'ESTIMATED' ? 'Estimated' : r.status === 'AWAITING_GOOGLE' ? 'Awaiting Google' : 'Origin under review'}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  )
}

export function AdEarnings() {
  const [summary, setSummary] = useState<Json | null>(null)
  const [lines, setLines] = useState<Json[]>([])
  const [error, setError] = useState('')
  useEffect(() => {
    Promise.all([call('get', '/earnings/summary'), call('get', '/earnings/lines')])
      .then(([s, l]) => {
        setSummary(s)
        setLines(l.lines || [])
      })
      .catch((e) => setError(errorDetail(e)))
  }, [])
  if (!summary) return <p className="text-sm text-gray-500">{error || 'Loading…'}</p>
  const Card = ({ title, v }: { title: string; v: Json }) => (
    <div className="rounded-xl border border-gray-200 p-4 dark:border-gray-700">
      <h2 className="mb-2 font-semibold">{title}</h2>
      <dl className="grid grid-cols-2 gap-1 text-sm">
        <dt>Estimated (not withdrawable)</dt><dd>{v.estimated} USD</dd>
        <dt>Held (pending account link or review)</dt><dd>{v.held} USD</dd>
        <dt>Available</dt><dd>{v.available} USD</dd>
        <dt>Paid</dt><dd>{v.paid} USD</dd>
        <dt>Adjusted (superseded)</dt><dd>{v.adjustments_superseded} USD</dd>
        <dt className="text-amber-700 dark:text-amber-400">Missed — KYC not approved (not payable)</dt>
        <dd className="text-amber-700 dark:text-amber-400">{v.missed ?? '0.00'} USD</dd>
        {v.missed_estimated && v.missed_estimated !== '0.00' && (<>
          <dt className="text-amber-700 dark:text-amber-400">Estimated missed this period (not payable)</dt>
          <dd className="text-amber-700 dark:text-amber-400">{v.missed_estimated} USD</dd>
        </>)}
      </dl>
    </div>
  )
  return (
    <div className="space-y-6">
      <p className="text-sm text-gray-600 dark:text-gray-300">{summary.note}</p>
      <div className="grid gap-4 md:grid-cols-2">
        <Card title="As the creative (20% personal submission / 10% nomination)" v={summary.creative} />
        <Card title="As the direct sponsor (1%)" v={summary.sponsor} />
      </div>
      <DailyEarnings />
      <MissedEarnings
        endpoint="/api/v1/advertising/earnings/missed"
        title="Missed advertising earnings — KYC Verification Required"
        emptyText="You have no missed advertising earnings."
      />
      <section className="overflow-x-auto rounded-xl border border-gray-200 p-4 dark:border-gray-700">
        <h2 className="mb-2 font-semibold">Monthly releases</h2>
        {lines.length === 0 ? <p className="text-sm text-gray-500">No released months yet.</p> : (
          <table className="w-full text-xs sm:text-sm">
            <thead className="text-left text-gray-500"><tr>
              {['Month', 'Role', 'Entry', 'Original type', 'Level', 'Source', 'Rate %', 'Amount', 'Status', 'Payout'].map((h) =>
                <th key={h} className="whitespace-nowrap py-1 pr-3">{h}</th>)}</tr></thead>
            <tbody>
              {lines.map((l) => (
                <tr key={l.id} className="border-t border-gray-100 dark:border-gray-700">
                  <td className="pr-3">{l.period}</td><td className="pr-3">{l.role}</td><td className="pr-3">#{l.contest_entry_id}</td>
                  <td className="pr-3">{l.original_submission_type || 'under review'}</td><td className="pr-3">{l.contest_level || '—'}</td>
                  <td className="pr-3">{l.source === 'MYHIGH5' ? 'MyHigh5 ads' : 'Google AdSense'}</td>
                  <td className="pr-3">{l.applied_percentage}</td><td className="pr-3">{l.amount} USD</td>
                  <td className="pr-3">{l.status === 'MISSED_KYC' ? 'Missed (KYC) — not payable' : l.status}</td><td className="pr-3">{l.payout_status || '—'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>
    </div>
  )
}
