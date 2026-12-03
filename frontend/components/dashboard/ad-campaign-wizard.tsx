'use client'

import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { AdCreativeCard, CTA_LABELS, domainOf, type Placement } from '@/components/ads/ad-creative-card'
import { browserTimeZone, call, durationMinutes, errorCode, errorDetail, formatDuration, isNetworkError, type Json,
  newClientKey, timeZones } from './ad-api'
import { AdCreditPurchase } from './ad-credit-purchase'
import { AD_IMAGE_TYPES, AD_MIN_SIDE, AD_UPLOAD_MAX_BYTES, AdImageCropper, type CropRatio } from './ad-image-cropper'
import { useAdText } from './ad-text'

export const STEPS = ['campaign', 'creative', 'audience', 'budget', 'preview', 'review'] as const
export type Step = typeof STEPS[number]
export type SaveState = 'idle' | 'pending' | 'saving' | 'saved' | 'error' | 'offline' | 'conflict'

export const LIMITS = { headline: 40, body: 125, display_name: 60 }
const CAMPAIGN_FIELDS = ['name', 'objective', 'budget', 'daily_cap', 'start', 'end', 'tz', 'startMode', 'countriesMode',
  'countries', 'pagesMode', 'pages', 'placements', 'rate'] as const
const CREATIVE_FIELDS = ['headline', 'body', 'display_name', 'cta_code', 'destination_url'] as const
type CampaignField = typeof CAMPAIGN_FIELDS[number]
type CreativeField = typeof CREATIVE_FIELDS[number]
type Form = Record<CampaignField | CreativeField, any>

const NEW_KEY = 'mh5-adv-new-draft-key'
const pendingKey = (id: number) => `mh5-adv-pending-${id}`

/** "2027-01-10T18:00:00+03:00" -> "2027-01-10T18:00" (datetime-local in the campaign's zone). */
function localInput(value?: string | null): string {
  return value ? value.slice(0, 16) : ''
}

export function isHttpsUrl(value: string): boolean {
  if (!/^https:\/\//i.test(value || '')) return false
  try {
    const u = new URL(value)
    return !!u.hostname && u.hostname.includes('.')
  } catch {
    return false
  }
}

function emptyForm(tz: string): Form {
  return {
    name: '', objective: '', budget: '', daily_cap: '', start: '', end: '', tz, startMode: 'approval',
    countriesMode: 'ALL', countries: [], pagesMode: 'ALL', pages: [], placements: ['IN_FEED'], rate: '',
    headline: '', body: '', display_name: '', cta_code: '', destination_url: '',
  }
}

/** The form as the server sees a campaign and its editable creative. */
export function formFrom(c: Json | null, cr: Json | null, tz: string): Form {
  const f = emptyForm(tz)
  if (c) {
    const s = c.schedule || {}
    const t = c.targeting || {}
    Object.assign(f, {
      name: c.name || '', objective: c.objective || '', budget: Number(c.budget_total) > 0 ? c.budget_total : '',
      daily_cap: c.daily_cap || '', tz: s.timezone || tz, startMode: s.starts_after_approval ? 'approval' : 'scheduled',
      start: s.starts_after_approval ? '' : localInput(s.start_at_local), end: localInput(s.end_at_local),
      countriesMode: t.countries_mode || 'ALL', countries: t.countries || [], pagesMode: t.page_types_mode || 'ALL',
      pages: t.page_types || [], placements: c.placements?.length ? c.placements : ['IN_FEED'], rate: c.unit_rate_usd || '',
    })
  }
  if (cr) {
    for (const k of CREATIVE_FIELDS) f[k] = cr[k] || ''
  }
  return f
}

/** The creative the builder edits: the newest one that is not archived. */
export function editableCreative(c: Json | null): Json | null {
  const list: Json[] = (c?.creatives || []).filter((x: Json) => x.review_status !== 'ARCHIVED')
  return list.length ? list[list.length - 1] : null
}

/** Client-side checks that mirror the server, so autosave never sends a value the server would refuse
 * (one bad field would otherwise block saving the others). Returns field -> message key. */
export function fieldProblems(f: Form, ctx: { minBudget?: string | null; minRate?: string | null; pkg: string }) {
  const p: Record<string, string> = {}
  for (const k of ['headline', 'body', 'display_name'] as const) {
    if ((f[k] || '').length > LIMITS[k]) p[k] = 'errors.too_long'
  }
  if (f.destination_url && !isHttpsUrl(f.destination_url)) p.destination_url = 'errors.https'
  if (f.budget !== '') {
    const b = Number(f.budget)
    if (!Number.isFinite(b) || b <= 0) p.budget = 'errors.budget_positive'
    else if (ctx.pkg === 'cpm' && ctx.minBudget && b < Number(ctx.minBudget)) p.budget = 'errors.budget_minimum'
  }
  if (f.daily_cap !== '') {
    const d = Number(f.daily_cap)
    if (!Number.isFinite(d) || d <= 0) p.daily_cap = 'errors.daily_positive'
    else if (f.budget !== '' && d > Number(f.budget)) p.daily_cap = 'errors.daily_above_budget'
  }
  if (ctx.pkg !== 'cpm' && f.rate !== '' && ctx.minRate && Number(f.rate) < Number(ctx.minRate)) p.rate = 'errors.rate_minimum'
  if (f.countriesMode === 'LIST' && !f.countries.length) p.countries = 'errors.countries_empty'
  if (f.pagesMode === 'LIST' && !f.pages.length) p.pages = 'errors.pages_empty'
  const dur = f.startMode === 'scheduled' ? durationMinutes(f.start, f.end) : null
  if (dur != null && dur <= 0) p.end = 'errors.end_before_start'
  if (f.end && Date.parse(`${f.end}:00Z`) < Date.now() - 36 * 3600 * 1000) p.end = 'errors.end_past'
  return p
}

/** The campaign PATCH for the changed fields that pass the client checks. */
export function campaignPatch(f: Form, changed: Set<string>, problems: Record<string, string>, pkg: string): Json {
  const body: Json = {}
  const clear: string[] = []
  const ok = (k: string) => changed.has(k) && !problems[k]
  if (ok('name') && f.name.trim()) body.name = f.name.trim()
  if (ok('objective') && f.objective) body.objective = f.objective
  if (ok('budget') && f.budget !== '') body.budget = f.budget
  if (ok('daily_cap')) {
    if (f.daily_cap === '') clear.push('daily_cap')
    else body.daily_cap = f.daily_cap
  }
  if (changed.has('tz') || changed.has('start') || changed.has('end') || changed.has('startMode')) {
    if (!problems.end) {
      body.timezone = f.tz
      if (f.startMode === 'approval') body.start_after_approval = true
      else if (f.start) body.start_at = f.start
      if (f.end) body.end_at = f.end
      else if (changed.has('end')) clear.push('end_at')
    }
  }
  if ((changed.has('countriesMode') || changed.has('countries')) && !problems.countries) {
    body.countries_mode = f.countriesMode
    body.countries = f.countriesMode === 'LIST' ? f.countries : []
  }
  if ((changed.has('pagesMode') || changed.has('pages') || changed.has('placements')) && !problems.pages) {
    body.page_types_mode = f.pagesMode
    body.page_types = f.pagesMode === 'LIST' ? f.pages : []
    body.placements = f.placements
  }
  if (ok('rate') && pkg !== 'cpm' && f.rate) body.unit_rate = f.rate
  if (clear.length) body.clear = clear
  return body
}

function Field({ label, error, hint, children, counter }: {
  label: string; error?: string; hint?: string; children: React.ReactNode; counter?: React.ReactNode
}) {
  return (
    <label className="block text-sm">
      <span className="flex items-center justify-between gap-2"><span className="font-medium">{label}</span>{counter}</span>
      {children}
      {hint ? <span className="mt-1 block text-xs text-gray-500">{hint}</span> : null}
      {error ? <span role="alert" className="mt-1 block text-xs text-red-600">{error}</span> : null}
    </label>
  )
}

function Counter({ value, max }: { value: string; max: number }) {
  const n = (value || '').length
  return <span data-testid="char-counter" className={`text-[11px] ${n > max ? 'font-semibold text-red-600' : 'text-gray-500'}`}>{n}/{max}</span>
}

const inputCls = 'mt-1 block w-full rounded border border-gray-300 px-2 py-2 text-sm dark:border-gray-600 dark:bg-gray-900'

/** Guided campaign builder: campaign -> ad creative (image, title, description, destination, button) ->
 * audience -> budget and schedule -> preview -> review and submit. Every change is saved automatically to
 * the server (the draft can be resumed on any device); nothing is charged until the advertiser submits. */
export function CampaignWizard({ campaignId, catalog, overview, initialStep, onExit, onChanged, onNavigate }: {
  campaignId?: number | null
  catalog: Json
  overview: Json
  initialStep?: Step
  onExit: (message?: string) => void
  onChanged: () => void
  onNavigate?: (campaignId: number, step: Step) => void
}) {
  const tx = useAdText()
  const tz0 = useMemo(() => browserTimeZone(), [])
  const [step, setStep] = useState<Step>(initialStep && STEPS.includes(initialStep) ? initialStep : 'campaign')
  const [campaign, setCampaign] = useState<Json | null>(null)
  const [creative, setCreative] = useState<Json | null>(null)
  const [form, setForm] = useState<Form>(() => emptyForm(tz0))
  const [pkg, setPkg] = useState<string>('cpm')
  const [loading, setLoading] = useState(!!campaignId)
  const [loadError, setLoadError] = useState('')
  const [saveState, setSaveState] = useState<SaveState>('idle')
  const [saveError, setSaveError] = useState('')
  const [notice, setNotice] = useState('')
  const [cropFile, setCropFile] = useState<File | null>(null)
  const [upload, setUpload] = useState<{ progress: number | null; error: string; retry?: { blob: Blob; name: string } }>({ progress: null, error: '' })
  const [device, setDevice] = useState<'desktop' | 'mobile'>('desktop')
  const [terms, setTerms] = useState(false)
  const [submitting, setSubmitting] = useState(false)
  const [submitError, setSubmitError] = useState('')
  const [estimate, setEstimate] = useState<Json | null>(null)
  const [query, setQuery] = useState('')
  const [region, setRegion] = useState('')

  const changed = useRef<{ campaign: Set<string>; creative: Set<string> }>({ campaign: new Set(), creative: new Set() })
  const formRef = useRef(form)
  formRef.current = form
  const campaignRef = useRef<Json | null>(null)
  campaignRef.current = campaign
  const creativeRef = useRef<Json | null>(null)
  creativeRef.current = creative
  const saving = useRef<Promise<boolean> | null>(null)
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null)

  const packages: Json[] = useMemo(() => (catalog.packages || []).filter((p: Json) => !p.booking), [catalog.packages])
  const selected: Json = packages.find((p) => p.code === pkg) || packages[0] || {}
  const minBudget: string | null = selected.minimum_budget || overview.min_campaign_budget_usd || null
  const problems = fieldProblems(form, { minBudget, minRate: selected.minimum_rate, pkg })
  const locked = campaign ? !['DRAFT', 'CHANGES_REQUESTED'].includes(campaign.status) : false
  const budgetLocked = campaign?.status === 'CHANGES_REQUESTED'

  // ------------------------------------------------------------ load / resume
  const persistPending = useCallback(() => {
    const c = campaignRef.current
    if (!c) return
    const pend = { version: c.edit_version, campaign: Array.from(changed.current.campaign),
      creative: Array.from(changed.current.creative), form: formRef.current, at: Date.now() }
    try {
      if (pend.campaign.length || pend.creative.length) localStorage.setItem(pendingKey(c.id), JSON.stringify(pend))
      else localStorage.removeItem(pendingKey(c.id))
    } catch { /* storage unavailable: the server copy is the backup */ }
  }, [])

  const adopt = useCallback((c: Json, opts: { resetForm?: boolean } = {}) => {
    setCampaign(c)
    campaignRef.current = c
    const cr = editableCreative(c)
    setCreative(cr)
    creativeRef.current = cr
    setPkg(c.package || 'cpm')
    if (opts.resetForm) {
      setForm(formFrom(c, cr, tz0))
      changed.current = { campaign: new Set(), creative: new Set() }
    }
  }, [tz0])

  const load = useCallback(async (id: number) => {
    setLoading(true)
    setLoadError('')
    try {
      const c = await call('get', `/advertiser/campaigns/${id}`)
      adopt(c, { resetForm: true })
      // Changes typed while offline (or before a refresh) are re-applied if the server copy did not move on.
      try {
        const raw = localStorage.getItem(pendingKey(id))
        if (raw) {
          const pend = JSON.parse(raw)
          if (pend.version === c.edit_version && (pend.campaign?.length || pend.creative?.length)) {
            setForm((f) => {
              const next = { ...f }
              for (const k of [...pend.campaign, ...pend.creative]) next[k as keyof Form] = pend.form[k]
              return next
            })
            changed.current = { campaign: new Set(pend.campaign), creative: new Set(pend.creative) }
            setSaveState('pending')
            setNotice(tx('save.recovered'))
          } else {
            localStorage.removeItem(pendingKey(id))
          }
        }
      } catch { /* ignore */ }
    } catch (e) {
      setLoadError(errorDetail(e))
    } finally {
      setLoading(false)
    }
  }, [adopt, tx])

  useEffect(() => {
    if (campaignId) load(campaignId)
  }, [campaignId, load])

  // ------------------------------------------------------------ saving
  const flush = useCallback(async (): Promise<boolean> => {
    if (saving.current) {
      await saving.current
    }
    const run = (async () => {
      const f = formRef.current
      const probs = fieldProblems(f, { minBudget, minRate: selected.minimum_rate, pkg })
      const camp = changed.current.campaign
      const crea = changed.current.creative
      let c = campaignRef.current
      if (!c && !f.name.trim()) return true                        // nothing to create yet
      if (c && !camp.size && !crea.size) return true
      setSaveState('saving')
      setSaveError('')
      try {
        if (!c) {
          let key = ''
          try { key = localStorage.getItem(NEW_KEY) || '' } catch { /* ignore */ }
          if (!key) {
            key = newClientKey('camp')
            try { localStorage.setItem(NEW_KEY, key) } catch { /* ignore */ }
          }
          const body: Json = { name: f.name.trim(), package: pkg, client_key: key, timezone: f.tz,
            objective: f.objective || null, placements: f.placements,
            countries_mode: f.countriesMode, countries: f.countriesMode === 'LIST' ? f.countries : [],
            page_types_mode: f.pagesMode, page_types: f.pagesMode === 'LIST' ? f.pages : [] }
          if (f.budget && !probs.budget) body.budget = f.budget
          if (f.daily_cap && !probs.daily_cap) body.daily_cap = f.daily_cap
          if (f.end && !probs.end) body.end_at = f.end
          if (f.startMode === 'scheduled' && f.start && !probs.end) body.start_at = f.start
          if (pkg !== 'cpm' && f.rate && !probs.rate) body.unit_rate = f.rate
          if (body.countries_mode === 'LIST' && !body.countries.length) body.countries_mode = 'ALL'
          if (body.page_types_mode === 'LIST' && !body.page_types.length) body.page_types_mode = 'ALL'
          c = await call('post', '/advertiser/campaigns', body)
          try { localStorage.removeItem(NEW_KEY) } catch { /* ignore */ }
          camp.clear()
          adopt(c as Json)
          onNavigate?.((c as Json).id, step)
          onChanged()
        } else if (camp.size && !locked) {
          const sent = new Set(camp)
          const patch = campaignPatch(f, sent, probs, pkg)
          if (Object.keys(patch).length) {
            c = await call('patch', `/advertiser/campaigns/${c.id}`, { ...patch, expected_version: c.edit_version })
            adopt(c as Json)
          }
          for (const k of sent) if (!probs[k]) camp.delete(k)
        }
        if (crea.size && !locked) {
          const sent = new Set(crea)
          const body: Json = {}
          for (const k of sent) if (!probs[k]) body[k] = f[k as CreativeField] || null
          let cr = creativeRef.current
          if (Object.keys(body).length) {
            if (!cr) {
              cr = await call('post', `/advertiser/campaigns/${(c as Json).id}/creatives`,
                { ...body, client_key: `cr-${(c as Json).id}-main` })
            } else {
              cr = await call('patch', `/advertiser/campaigns/${(c as Json).id}/creatives/${cr.id}`,
                { ...body, expected_version: cr.edit_version })
            }
            setCreative(cr)
            creativeRef.current = cr
          }
          for (const k of sent) if (!probs[k]) crea.delete(k)
        }
        persistPending()
        const left = camp.size + crea.size
        setSaveState(left ? 'pending' : 'saved')
        if (left) setSaveError(tx('save.fix_fields'))
        return left === 0
      } catch (e) {
        persistPending()
        if (errorCode(e) === 'EDIT_CONFLICT') {
          setSaveState('conflict')
        } else if (isNetworkError(e)) {
          setSaveState('offline')
        } else {
          setSaveState('error')
          setSaveError(errorDetail(e))
        }
        return false
      }
    })()
    saving.current = run
    try {
      return await run
    } finally {
      if (saving.current === run) saving.current = null
    }
  }, [adopt, locked, minBudget, onChanged, onNavigate, persistPending, pkg, selected.minimum_rate, step, tx])

  const schedule = useCallback(() => {
    if (timer.current) clearTimeout(timer.current)
    setSaveState('pending')
    timer.current = setTimeout(() => { flush() }, 800)
  }, [flush])

  const set = (k: keyof Form, v: any) => {
    setForm((f) => ({ ...f, [k]: v }))
    formRef.current = { ...formRef.current, [k]: v }
    if ((CREATIVE_FIELDS as readonly string[]).includes(k)) changed.current.creative.add(k)
    else changed.current.campaign.add(k)
    persistPending()
    schedule()
  }

  // retry when the connection returns, warn before leaving with unsaved changes
  useEffect(() => {
    const online = () => { if (saveState === 'offline') flush() }
    const leave = (e: BeforeUnloadEvent) => {
      if (changed.current.campaign.size || changed.current.creative.size || saving.current) {
        e.preventDefault()
        e.returnValue = ''
      }
    }
    window.addEventListener('online', online)
    window.addEventListener('beforeunload', leave)
    return () => { window.removeEventListener('online', online); window.removeEventListener('beforeunload', leave) }
  }, [flush, saveState])
  useEffect(() => {
    if (saveState !== 'offline') return
    const id = setInterval(() => { flush() }, 15000)
    return () => clearInterval(id)
  }, [flush, saveState])
  useEffect(() => () => { if (timer.current) clearTimeout(timer.current) }, [])

  // estimate (an upper bound from the approved price; never a delivery promise)
  useEffect(() => {
    setEstimate(null)
    if (!(Number(form.budget) > 0) || problems.budget) return
    let cancelled = false
    call('get', `/advertiser/estimate?package=${encodeURIComponent(pkg)}&budget=${encodeURIComponent(form.budget)}`
      + (form.rate && pkg !== 'cpm' ? `&rate=${encodeURIComponent(form.rate)}` : ''))
      .then((r) => { if (!cancelled) setEstimate(r) })
      .catch(() => { if (!cancelled) setEstimate(null) })
    return () => { cancelled = true }
  }, [pkg, form.budget, form.rate, problems.budget])

  const go = async (next: Step) => {
    if (!campaignRef.current && next !== 'campaign') {
      if (!formRef.current.name.trim()) {
        setNotice(tx('errors.name_first'))
        return
      }
      const ok = await flush()
      if (!ok && !campaignRef.current) return
    } else {
      flush()
    }
    setNotice('')
    setStep(next)
    if (campaignRef.current) onNavigate?.(campaignRef.current.id, next)
    if (typeof window !== 'undefined') window.scrollTo?.({ top: 0, behavior: 'smooth' })
  }

  // ------------------------------------------------------------ image upload
  const ensureCreative = async (): Promise<Json | null> => {
    await flush()
    const c = campaignRef.current
    if (!c) return null
    if (creativeRef.current) return creativeRef.current
    const cr = await call('post', `/advertiser/campaigns/${c.id}/creatives`, { client_key: `cr-${c.id}-main` })
    setCreative(cr)
    creativeRef.current = cr
    return cr
  }

  const pickFile = (file: File | undefined) => {
    setUpload({ progress: null, error: '' })
    if (!file) return
    if (!AD_IMAGE_TYPES.includes(file.type)) {
      setUpload({ progress: null, error: tx('image.error_type') })
      return
    }
    if (file.size > 25 * 1024 * 1024) {
      setUpload({ progress: null, error: tx('image.error_too_large') })
      return
    }
    setCropFile(file)
  }

  const sendImage = async (blob: Blob, name: string) => {
    setCropFile(null)
    setUpload({ progress: 0, error: '' })
    try {
      const cr = await ensureCreative()
      const c = campaignRef.current
      if (!cr || !c) throw new Error(tx('errors.name_first'))
      const fd = new FormData()
      fd.append('file', blob, name)
      const out = await call('post', `/advertiser/campaigns/${c.id}/creatives/${cr.id}/image`, fd, {
        onUploadProgress: (ev: { loaded: number; total?: number }) =>
          setUpload((u) => ({ ...u, progress: ev.total ? Math.round((ev.loaded * 100) / ev.total) : null })),
      })
      setCreative(out)
      creativeRef.current = out
      setUpload({ progress: null, error: '' })
      onChanged()
    } catch (e) {
      setUpload({ progress: null, error: isNetworkError(e) ? tx('image.error_network') : errorDetail(e), retry: { blob, name } })
    }
  }

  const removeImage = async () => {
    const c = campaignRef.current
    const cr = creativeRef.current
    if (!c || !cr) return
    try {
      const out = await call('delete', `/advertiser/campaigns/${c.id}/creatives/${cr.id}/image?expected_version=${cr.edit_version}`)
      setCreative(out)
      creativeRef.current = out
    } catch (e) {
      setUpload({ progress: null, error: errorDetail(e) })
    }
  }

  // ------------------------------------------------------------ submit
  const submit = async () => {
    setSubmitError('')
    setSubmitting(true)
    try {
      const ok = await flush()
      if (!ok) throw new Error(tx('save.not_saved_submit'))
      const c = campaignRef.current
      if (!c) return
      await call('post', `/advertiser/campaigns/${c.id}/submit`)
      try { localStorage.removeItem(pendingKey(c.id)) } catch { /* ignore */ }
      onChanged()
      onExit(tx('review.submitted'))
    } catch (e) {
      if (errorCode(e) === 'INVALID_STATE' && campaignRef.current) {
        await load(campaignRef.current.id)               // already submitted from another tab: show the truth
      }
      setSubmitError(errorDetail(e))
    } finally {
      setSubmitting(false)
    }
  }

  // ------------------------------------------------------------ derived
  const countryNames: Record<string, string> = useMemo(
    () => Object.fromEntries((catalog.countries || []).map((c: Json) => [c.code, c.name])), [catalog.countries])
  const pageTypes: Json[] = useMemo(() => catalog.page_types || [], [catalog.page_types])
  const allowedPlacements = useMemo(() => {
    const rendered = pageTypes.filter((p) => p.rendered && (form.pagesMode === 'ALL' || form.pages.includes(p.code)))
    return Array.from(new Set(rendered.flatMap((p) => p.placements as string[])))
  }, [pageTypes, form.pagesMode, form.pages])
  const placements: string[] = form.placements.filter((p: string) => allowedPlacements.includes(p))
  const matches = (catalog.countries || []).filter((c: Json) => !form.countries.includes(c.code) && query.trim()
    && (c.name.toLowerCase().includes(query.trim().toLowerCase()) || c.code.toLowerCase() === query.trim().toLowerCase())).slice(0, 8)
  const groups: Json[] = catalog.country_groups || []
  const previewCreative = { ...(creative || {}), ...Object.fromEntries(CREATIVE_FIELDS.map((k) => [k, form[k]])),
    destination_domain: domainOf(form.destination_url) }
  const credit = Number(campaign?.budget?.available_credit ?? overview.available_credit ?? 0)
  const budgetNum = Number(form.budget || 0)
  const shortfall = campaign?.status === 'DRAFT' && budgetNum > credit ? (budgetNum - credit).toFixed(2) : null
  const missing: string[] = creative?.missing_for_review || (creative ? [] : ['headline', 'display_name', 'cta_code', 'destination_url'])
  const pendingSaves = changed.current.campaign.size + changed.current.creative.size
  const blockers: string[] = [
    !campaign && tx('blockers.no_draft'),
    !(Number(form.budget) > 0) && tx('blockers.budget'),
    !!problems.budget && tx(problems.budget, { min: minBudget }),
    !form.end && tx('blockers.end'),
    !!problems.end && tx(problems.end),
    !placements.length && tx('blockers.placements'),
    ...missing.map((m) => tx(`blockers.missing_${m}`)),
    !!shortfall && tx('blockers.credit', { amount: shortfall }),
    overview.pricing_state !== 'CONFIGURED' && tx('blockers.pricing'),
    !overview.campaigns_enabled && tx('blockers.closed'),
    !selected.purchasable && selected.disabled_reason && tx('blockers.package', { reason: selected.disabled_reason }),
    !terms && tx('blockers.terms'),
    pendingSaves > 0 && saveState !== 'saving' && tx('blockers.unsaved'),
  ].filter(Boolean) as string[]

  if (loading) return <p className="text-sm text-gray-500" role="status">{tx('common.loading')}</p>
  if (loadError) {
    return (
      <div className="space-y-2 text-sm">
        <p role="alert" className="text-red-600">{loadError}</p>
        <button type="button" className="rounded border px-3 py-1.5" onClick={() => campaignId && load(campaignId)}>{tx('common.retry')}</button>
        <button type="button" className="ml-2 rounded border px-3 py-1.5" onClick={() => onExit()}>{tx('wizard.back_to_campaigns')}</button>
      </div>
    )
  }

  const stepIndex = STEPS.indexOf(step)
  const err = (k: string) => (problems[k] ? tx(problems[k], { min: minBudget, rate: selected.minimum_rate }) : undefined)

  return (
    <section data-testid="campaign-wizard" className="space-y-4 rounded-xl border border-gray-200 bg-white p-3 dark:border-gray-700 dark:bg-gray-800 sm:p-5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="text-lg font-semibold">{campaign ? tx('wizard.edit_title', { name: campaign.name }) : tx('wizard.new_title')}</h2>
          <p className="text-xs text-gray-500">{tx('wizard.subtitle')}</p>
        </div>
        <SaveIndicator state={saveState} error={saveError} onRetry={() => flush()} onReload={() => campaign && load(campaign.id)} />
      </div>

      <ol className="grid grid-cols-3 gap-1 text-xs sm:grid-cols-6" aria-label={tx('wizard.steps')}>
        {STEPS.map((s, i) => (
          <li key={s}>
            <button type="button" onClick={() => go(s)} aria-current={s === step ? 'step' : undefined}
              disabled={!campaign && s !== 'campaign'}
              className={`w-full rounded px-2 py-2 text-left disabled:opacity-50 ${s === step ? 'bg-blue-600 text-white'
                : i < stepIndex ? 'bg-blue-50 text-blue-800 dark:bg-blue-950/40 dark:text-blue-200' : 'bg-gray-100 dark:bg-gray-700'}`}>
              <span className="block font-semibold">{i + 1}. {tx(`steps.${s}`)}</span>
            </button>
          </li>
        ))}
      </ol>

      {notice ? <p role="status" className="rounded bg-amber-50 p-2 text-xs text-amber-800 dark:bg-amber-950/30 dark:text-amber-200">{notice}</p> : null}
      {campaign && (campaign.review_note || (campaign.review_issues || []).length || (creative?.review_issues || []).length) ? (
        <div data-testid="wizard-review-notes" className="rounded border border-amber-300 bg-amber-50 p-2 text-sm text-amber-800 dark:bg-amber-950/30 dark:text-amber-200">
          <p className="font-medium">{tx('wizard.reviewer_notes')}</p>
          {campaign.review_note ? <p>{campaign.review_note}</p> : null}
          {[...(campaign.review_issues || []), ...(creative?.review_issues || [])].map((i: Json, n: number) => (
            <p key={n}>{tx(`issue_categories.${i.category}`)}: {i.note || tx('wizard.needs_changes')}</p>))}
        </div>
      ) : null}
      {locked ? <p className="rounded bg-gray-100 p-2 text-sm dark:bg-gray-700">{tx('wizard.locked')}</p> : null}

      {step === 'campaign' ? (
        <div className="space-y-4">
          <Field label={tx('campaign.name')} hint={tx('campaign.name_hint')} error={!form.name.trim() && campaign ? tx('errors.name_required') : undefined}>
            <input value={form.name} maxLength={160} disabled={locked} onChange={(e) => set('name', e.target.value)}
              aria-label={tx('campaign.name')} className={inputCls} />
          </Field>
          <fieldset className="space-y-2">
            <legend className="text-sm font-medium">{tx('campaign.objective')}</legend>
            <div className="grid gap-2 sm:grid-cols-3">
              {(catalog.objectives || []).map((o: Json) => (
                <label key={o.code} className={`flex cursor-pointer items-start gap-2 rounded-lg border p-3 text-sm ${form.objective === o.code
                  ? 'border-blue-600 ring-1 ring-blue-600' : 'border-gray-200 dark:border-gray-700'}`}>
                  <input type="radio" name="objective" checked={form.objective === o.code} disabled={locked}
                    onChange={() => set('objective', o.code)} className="mt-1" />
                  <span><span className="block font-medium">{tx(`objectives.${o.code}`)}</span>
                    <span className="block text-xs text-gray-500">{tx(`objectives.${o.code}_hint`)}</span></span>
                </label>
              ))}
            </div>
            <p className="text-xs text-gray-500">{tx('campaign.objective_note')}</p>
          </fieldset>
          <fieldset className="space-y-2">
            <legend className="text-sm font-medium">{tx('campaign.package')}</legend>
            <div className="grid gap-2 sm:grid-cols-2">
              {packages.map((p) => (
                <label key={p.code} data-testid={`package-card-${p.code}`}
                  className={`block rounded-lg border p-3 text-xs ${p.can_draft && !campaign ? 'cursor-pointer' : ''} ${!p.can_draft ? 'opacity-60' : ''} ${pkg === p.code
                    ? 'border-blue-600 ring-1 ring-blue-600' : 'border-gray-200 dark:border-gray-700'}`}>
                  <span className="flex items-center gap-2">
                    <input type="radio" name="package" checked={pkg === p.code} disabled={!p.can_draft || !!campaign}
                      onChange={() => { setPkg(p.code); set('rate', '') }} aria-label={p.name} />
                    <span className="text-sm font-semibold">{p.name}</span>
                    <span className="ml-auto font-medium">{p.price_label}</span>
                  </span>
                  <span className="mt-1 block text-gray-600 dark:text-gray-300">{tx('campaign.billed_for', { event: p.billable_event })}</span>
                  {p.disabled_reason ? <span className="mt-1 block text-amber-700 dark:text-amber-400">{tx('campaign.not_available', { reason: p.disabled_reason })}</span> : null}
                </label>
              ))}
            </div>
            {campaign ? <p className="text-xs text-gray-500">{tx('campaign.package_fixed')}</p> : null}
          </fieldset>
        </div>
      ) : null}

      {step === 'creative' ? (
        <div className="grid gap-5 lg:grid-cols-[minmax(0,1fr)_minmax(0,360px)]">
          <div className="space-y-4">
            <div data-testid="image-section" className="space-y-2 rounded-lg border border-dashed border-gray-300 p-3 dark:border-gray-600">
              <p className="text-sm font-medium">{tx('image.title')}</p>
              <p className="text-xs text-gray-500">{tx('image.rules', { max: Math.round(AD_UPLOAD_MAX_BYTES / 1048576), min: AD_MIN_SIDE })}</p>
              <ul className="list-disc pl-5 text-xs text-gray-500">
                <li>{tx('image.spec_feed')}</li><li>{tx('image.spec_sidebar')}</li><li>{tx('image.spec_panel')}</li>
              </ul>
              {creative?.image_url ? (
                <div className="flex flex-wrap items-start gap-3">
                  {/* eslint-disable-next-line @next/next/no-img-element -- uploaded media, already resized by the server */}
                  <img data-testid="image-thumb" src={creative.image_url} alt={tx('image.title')}
                    className="h-32 w-32 rounded border border-gray-200 object-cover dark:border-gray-700" />
                  <div className="space-y-1 text-xs">
                    {creative.image ? <p>{tx('image.current', { w: creative.image.width, h: creative.image.height, kb: Math.round((creative.image.bytes || 0) / 1024) })}</p> : null}
                    {creative.compatibility ? Object.entries(creative.compatibility).map(([p, v]: [string, any]) => (
                      <p key={p} className={v.compatible ? 'text-green-700' : 'text-amber-700 dark:text-amber-400'}>
                        {tx(`placements.${p}`)}: {v.compatible ? tx('image.fits') : tx('image.fit_hint', { ratios: (v.ratios || []).join(' / ') })}</p>)) : null}
                  </div>
                </div>
              ) : <p className="text-xs text-amber-700 dark:text-amber-400">{tx('image.none')}</p>}
              {!locked ? (
                <div className="flex flex-wrap items-center gap-2">
                  <label className="cursor-pointer rounded bg-blue-600 px-3 py-1.5 text-sm text-white">
                    {creative?.image_url ? tx('image.replace') : tx('image.upload')}
                    <input type="file" accept="image/jpeg,image/png,image/webp" className="sr-only" aria-label={tx('image.upload')}
                      onChange={(e) => { pickFile(e.target.files?.[0]); e.target.value = '' }} />
                  </label>
                  {creative?.image_url && ['DRAFT', 'REJECTED', 'PENDING'].includes(creative.review_status) ? (
                    <button type="button" className="rounded border px-3 py-1.5 text-sm" onClick={removeImage}>{tx('image.remove')}</button>
                  ) : null}
                </div>
              ) : null}
              {cropFile ? <AdImageCropper file={cropFile} tx={tx} onCancel={() => setCropFile(null)}
                suggested={(placements.includes('SIDEBAR') && placements.length === 1 ? '6:5' : '1:1') as CropRatio}
                onDone={(blob, name) => sendImage(blob, name)} /> : null}
              {upload.progress != null ? (
                <div role="status" className="text-xs">{tx('image.uploading', { pct: upload.progress })}
                  <progress data-testid="upload-progress" max={100} value={upload.progress} className="block w-full" /></div>
              ) : null}
              {upload.error ? (
                <p role="alert" className="text-xs text-red-600">{upload.error}
                  {upload.retry ? <button type="button" className="ml-2 rounded border px-2 py-0.5"
                    onClick={() => upload.retry && sendImage(upload.retry.blob, upload.retry.name)}>{tx('common.retry')}</button> : null}</p>
              ) : null}
            </div>

            <Field label={tx('creative.headline')} hint={tx('creative.headline_hint')} error={err('headline')}
              counter={<Counter value={form.headline} max={LIMITS.headline} />}>
              <input value={form.headline} disabled={locked} onChange={(e) => set('headline', e.target.value)} aria-label={tx('creative.headline')} className={inputCls} />
            </Field>
            <Field label={tx('creative.description')} hint={tx('creative.description_hint')} error={err('body')}
              counter={<Counter value={form.body} max={LIMITS.body} />}>
              <textarea rows={3} value={form.body} disabled={locked} onChange={(e) => set('body', e.target.value)} aria-label={tx('creative.description')} className={inputCls} />
            </Field>
            <Field label={tx('creative.display_name')} hint={tx('creative.display_name_hint')} error={err('display_name')}
              counter={<Counter value={form.display_name} max={LIMITS.display_name} />}>
              <input value={form.display_name} disabled={locked} onChange={(e) => set('display_name', e.target.value)} aria-label={tx('creative.display_name')} className={inputCls} />
            </Field>
            <Field label={tx('creative.destination')} hint={form.destination_url && !problems.destination_url
              ? tx('creative.destination_shown', { domain: domainOf(form.destination_url) }) : tx('creative.destination_hint')} error={err('destination_url')}>
              <input type="url" inputMode="url" value={form.destination_url} disabled={locked} placeholder="https://"
                onChange={(e) => set('destination_url', e.target.value.trim())} aria-label={tx('creative.destination')} className={inputCls} />
            </Field>
            {form.destination_url && !problems.destination_url ? (
              <a href={form.destination_url} target="_blank" rel="noopener noreferrer nofollow" className="text-xs text-blue-600 underline">{tx('creative.test_destination')}</a>
            ) : null}
            <Field label={tx('creative.cta')} hint={tx('creative.cta_hint')}>
              <select value={form.cta_code} disabled={locked} onChange={(e) => set('cta_code', e.target.value)} aria-label={tx('creative.cta')} className={inputCls}>
                <option value="">{tx('creative.cta_choose')}</option>
                {(catalog.cta_presets || Object.entries(CTA_LABELS).map(([code, label]) => ({ code, label }))).map((o: Json) => (
                  <option key={o.code} value={o.code}>{o.label}</option>))}
              </select>
            </Field>
          </div>
          <aside className="space-y-2">
            <p className="text-sm font-medium">{tx('preview.live')}</p>
            <div data-testid="live-preview" className="rounded-lg border border-gray-200 bg-white/70 p-3 dark:border-gray-700 dark:bg-gray-900/40">
              <p className="mb-2 text-[11px] font-semibold uppercase tracking-wide text-gray-500">{tx('preview.sponsored')}</p>
              <AdCreativeCard creative={previewCreative} placement="IN_FEED" preview />
            </div>
          </aside>
        </div>
      ) : null}

      {step === 'audience' ? (
        <div className="space-y-5 text-sm">
          <fieldset className="space-y-2">
            <legend className="font-medium">{tx('audience.where')}</legend>
            <div className="flex flex-wrap gap-4">
              <label className="flex items-center gap-2"><input type="radio" name="countries-mode" disabled={locked} checked={form.countriesMode === 'ALL'}
                onChange={() => set('countriesMode', 'ALL')} />{tx('audience.all_countries')}</label>
              <label className="flex items-center gap-2"><input type="radio" name="countries-mode" disabled={locked} checked={form.countriesMode === 'LIST'}
                onChange={() => set('countriesMode', 'LIST')} />{tx('audience.chosen_countries')}</label>
            </div>
            {form.countriesMode === 'LIST' ? (
              <div className="space-y-2" data-testid="country-picker">
                {groups.length ? (
                  <div className="flex flex-wrap items-end gap-2">
                    <span className="w-full text-xs text-gray-500">{tx('audience.add_group')}</span>
                    {groups.map((g) => (
                      <button key={g.name} type="button" className="rounded-full border px-3 py-1 text-xs"
                        onClick={() => set('countries', Array.from(new Set([...form.countries, ...g.countries])))}>+ {g.name}</button>))}
                    <select value={region} onChange={(e) => setRegion(e.target.value)} aria-label={tx('audience.region')}
                      className="rounded border px-2 py-1 text-xs dark:bg-gray-900">
                      <option value="">{tx('audience.region')}</option>
                      {groups.flatMap((g) => (g.regions || []).map((r: Json) => (
                        <option key={`${g.name}/${r.name}`} value={`${g.name}/${r.name}`}>{g.name} — {r.name}</option>)))}
                    </select>
                    <button type="button" className="rounded border px-2 py-1 text-xs" disabled={!region} onClick={() => {
                      const [g, r] = region.split('/')
                      const codes = groups.find((x) => x.name === g)?.regions?.find((x: Json) => x.name === r)?.countries || []
                      set('countries', Array.from(new Set([...form.countries, ...codes])))
                      setRegion('')
                    }}>{tx('audience.add_region')}</button>
                  </div>
                ) : null}
                <div className="flex flex-wrap gap-1">
                  {form.countries.map((c: string) => (
                    <span key={c} className="flex items-center gap-1 rounded-full bg-gray-100 px-2 py-0.5 text-xs dark:bg-gray-700">
                      {countryNames[c] || c} ({c})
                      <button type="button" aria-label={tx('audience.remove_country', { name: countryNames[c] || c })}
                        onClick={() => set('countries', form.countries.filter((x: string) => x !== c))}>×</button>
                    </span>))}
                  {form.countries.length ? <button type="button" className="text-xs underline" onClick={() => set('countries', [])}>{tx('audience.clear_all')}</button> : null}
                </div>
                <input value={query} onChange={(e) => setQuery(e.target.value)} placeholder={tx('audience.search_countries')}
                  aria-label={tx('audience.search_countries')} className={inputCls} />
                {matches.length ? (
                  <ul role="listbox" className="max-h-40 overflow-auto rounded border dark:border-gray-700">
                    {matches.map((c: Json) => (
                      <li key={c.code}><button type="button" role="option" aria-selected={false} className="w-full px-2 py-2 text-left hover:bg-gray-100 dark:hover:bg-gray-700"
                        onClick={() => { set('countries', [...form.countries, c.code]); setQuery('') }}>{c.name} ({c.code})</button></li>))}
                  </ul>
                ) : null}
                {err('countries') ? <p role="alert" className="text-xs text-red-600">{err('countries')}</p> : null}
              </div>
            ) : null}
            <p className="text-xs text-gray-500">{tx('audience.country_source')}</p>
          </fieldset>
          <fieldset className="space-y-2">
            <legend className="font-medium">{tx('audience.pages')}</legend>
            <div className="flex flex-wrap gap-4">
              <label className="flex items-center gap-2"><input type="radio" name="pages-mode" disabled={locked} checked={form.pagesMode === 'ALL'}
                onChange={() => set('pagesMode', 'ALL')} />{tx('audience.all_pages')}</label>
              <label className="flex items-center gap-2"><input type="radio" name="pages-mode" disabled={locked} checked={form.pagesMode === 'LIST'}
                onChange={() => set('pagesMode', 'LIST')} />{tx('audience.chosen_pages')}</label>
            </div>
            {form.pagesMode === 'LIST' ? (
              <div className="flex flex-wrap gap-4" data-testid="page-types">
                {pageTypes.filter((p) => p.rendered).map((p) => (
                  <label key={p.code} className="flex items-center gap-2">
                    <input type="checkbox" checked={form.pages.includes(p.code)} disabled={locked}
                      onChange={(e) => set('pages', e.target.checked ? [...form.pages, p.code] : form.pages.filter((x: string) => x !== p.code))} />
                    {tx(`pages.${p.code}`)}
                  </label>))}
              </div>
            ) : null}
            {err('pages') ? <p role="alert" className="text-xs text-red-600">{err('pages')}</p> : null}
          </fieldset>
          <fieldset className="space-y-2">
            <legend className="font-medium">{tx('audience.placements')}</legend>
            <div className="flex flex-wrap gap-4" data-testid="placements">
              {['IN_FEED', 'SIDEBAR', 'IN_CONTENT'].map((p) => (
                <label key={p} className={`flex items-center gap-2 ${allowedPlacements.includes(p) ? '' : 'opacity-50'}`}>
                  <input type="checkbox" disabled={locked || !allowedPlacements.includes(p)} checked={placements.includes(p)}
                    onChange={(e) => set('placements', e.target.checked ? [...placements, p] : placements.filter((x) => x !== p))} />
                  {tx(`placements.${p}`)}
                </label>))}
            </div>
            <p className="text-xs text-gray-500">{tx('audience.placements_note')}</p>
          </fieldset>
          <div className="rounded border border-gray-200 p-2 text-xs text-gray-600 dark:border-gray-700 dark:text-gray-300">
            <p>{tx('audience.not_offered')}</p>
            <p>{tx('audience.minors')}</p>
            <p>{tx('audience.no_estimate')}</p>
          </div>
        </div>
      ) : null}

      {step === 'budget' ? (
        <div className="space-y-4 text-sm">
          {budgetLocked ? <p className="rounded bg-gray-100 p-2 text-xs dark:bg-gray-700">{tx('budget.locked')}</p> : null}
          <div className="grid gap-3 sm:grid-cols-2">
            <Field label={tx('budget.total')} error={err('budget')} hint={minBudget ? tx('budget.minimum', { min: minBudget }) : undefined}>
              <input type="number" min="0" step="0.01" inputMode="decimal" value={form.budget} disabled={locked || budgetLocked}
                onChange={(e) => set('budget', e.target.value)} aria-label={tx('budget.total')} className={inputCls} />
            </Field>
            <Field label={tx('budget.daily')} error={err('daily_cap')} hint={tx('budget.daily_hint')}>
              <input type="number" min="0" step="0.01" inputMode="decimal" value={form.daily_cap} disabled={locked || budgetLocked}
                onChange={(e) => set('daily_cap', e.target.value)} aria-label={tx('budget.daily')} className={inputCls} />
            </Field>
            {pkg !== 'cpm' ? (
              <Field label={tx('budget.rate', { unit: selected.billing_unit })} error={err('rate')} hint={tx('budget.rate_min', { rate: selected.minimum_rate })}>
                <input type="number" step="0.000001" value={form.rate} disabled={locked || budgetLocked} placeholder={selected.minimum_rate}
                  onChange={(e) => set('rate', e.target.value)} aria-label={tx('budget.rate', { unit: selected.billing_unit })} className={inputCls} />
              </Field>
            ) : null}
          </div>
          <div data-testid="charges-panel" className="space-y-1 rounded border border-gray-200 p-3 text-xs dark:border-gray-700">
            <p className="font-medium">{tx('budget.charges_title')}</p>
            <p>{tx('budget.price', { price: selected.price_label || '—' })}</p>
            <p>{tx('budget.billed_for', { event: selected.billable_event || '—' })}</p>
            <p>{tx('budget.never_above')}</p>
            <p>{tx('budget.reserved_on_submit', { amount: form.budget || '0.00' })}</p>
            <p>{tx('budget.unused')}</p>
            <p>{tx('budget.no_refund_auto')}</p>
            <p data-testid="ad-estimate" className="pt-1 text-gray-700 dark:text-gray-200">
              {estimate?.units != null ? tx('budget.estimate', { units: Number(estimate.units).toLocaleString('en-US'), unit: estimate.unit })
                : tx('budget.estimate_none')}</p>
          </div>
          <fieldset className="space-y-2">
            <legend className="font-medium">{tx('budget.schedule')}</legend>
            <Field label={tx('budget.timezone')}>
              <select value={form.tz} disabled={locked} onChange={(e) => set('tz', e.target.value)} aria-label={tx('budget.timezone')} className={inputCls}>
                {timeZones(form.tz).map((z) => <option key={z} value={z}>{z}</option>)}
              </select>
            </Field>
            <div className="flex flex-wrap gap-4">
              <label className="flex items-center gap-2"><input type="radio" name="start-mode" disabled={locked} checked={form.startMode === 'approval'}
                onChange={() => set('startMode', 'approval')} />{tx('budget.start_after_approval')}</label>
              <label className="flex items-center gap-2"><input type="radio" name="start-mode" disabled={locked} checked={form.startMode === 'scheduled'}
                onChange={() => set('startMode', 'scheduled')} />{tx('budget.start_scheduled')}</label>
            </div>
            <div className="grid gap-3 sm:grid-cols-2">
              {form.startMode === 'scheduled' ? (
                <Field label={tx('budget.start', { tz: form.tz })}>
                  <input type="datetime-local" value={form.start} disabled={locked} onChange={(e) => set('start', e.target.value)} aria-label={tx('budget.start', { tz: form.tz })} className={inputCls} />
                </Field>
              ) : null}
              <Field label={tx('budget.end', { tz: form.tz })} error={err('end')}>
                <input type="datetime-local" value={form.end} disabled={locked} onChange={(e) => set('end', e.target.value)} aria-label={tx('budget.end', { tz: form.tz })} className={inputCls} />
              </Field>
            </div>
            {form.startMode === 'scheduled' && durationMinutes(form.start, form.end) ? (
              <p className="text-xs text-gray-500">{tx('budget.duration', { d: formatDuration(durationMinutes(form.start, form.end)) })}</p>) : null}
            <p className="text-xs text-gray-500">{catalog.launch}</p>
          </fieldset>
        </div>
      ) : null}

      {step === 'preview' ? (
        <div className="space-y-3">
          <div className="flex gap-2" role="radiogroup" aria-label={tx('preview.device')}>
            {(['desktop', 'mobile'] as const).map((d) => (
              <button key={d} type="button" role="radio" aria-checked={device === d} onClick={() => setDevice(d)}
                className={`rounded-full border px-3 py-1 text-xs ${device === d ? 'border-blue-600 bg-blue-600 text-white' : ''}`}>{tx(`preview.${d}`)}</button>))}
          </div>
          <div data-testid={`preview-${device}`} className={device === 'mobile'
            ? 'mx-auto w-[360px] max-w-full rounded-[1.5rem] border-4 border-gray-800 bg-gray-50 p-3 dark:bg-gray-900' : 'flex flex-wrap gap-4'}>
            {(placements.length ? placements : ['IN_FEED']).filter((p) => device === 'desktop' || p !== 'SIDEBAR').map((p) => (
              <figure key={p} className={device === 'mobile' ? 'mb-3' : p === 'SIDEBAR' ? 'w-72' : p === 'IN_CONTENT' ? 'w-full max-w-[400px]' : 'w-full max-w-md'}>
                <figcaption className="mb-1 text-[11px] text-gray-500">{tx(`placements.${p}`)}</figcaption>
                <div data-testid="ad-preview" className="rounded-lg border border-gray-200 bg-white p-3 dark:border-gray-700 dark:bg-gray-800">
                  <p className="mb-2 text-[11px] font-semibold uppercase tracking-wide text-gray-500">{tx('preview.sponsored')}</p>
                  <AdCreativeCard creative={previewCreative} placement={p as Placement} preview />
                </div>
              </figure>))}
            {device === 'mobile' && placements.includes('SIDEBAR') ? <p className="text-xs text-gray-500">{tx('preview.sidebar_desktop_only')}</p> : null}
          </div>
          <p className="text-xs text-gray-500">{tx('preview.destination', { url: form.destination_url || '—' })}</p>
          <p className="text-xs text-gray-500">{tx('preview.matches_live')}</p>
        </div>
      ) : null}

      {step === 'review' ? (
        <div className="space-y-4 text-sm">
          <dl data-testid="review-summary" className="grid gap-x-4 gap-y-2 sm:grid-cols-[12rem_1fr]">
            <dt className="text-gray-500">{tx('review.campaign')}</dt><dd>{form.name || '—'}</dd>
            <dt className="text-gray-500">{tx('review.objective')}</dt><dd>{form.objective ? tx(`objectives.${form.objective}`) : '—'}</dd>
            <dt className="text-gray-500">{tx('review.package')}</dt><dd>{selected.name} · {selected.price_label}</dd>
            <dt className="text-gray-500">{tx('review.creative')}</dt>
            <dd><div className="max-w-sm rounded border border-gray-200 p-2 dark:border-gray-700">
              <p className="mb-1 text-[11px] font-semibold uppercase text-gray-500">{tx('preview.sponsored')}</p>
              <AdCreativeCard creative={previewCreative} placement="IN_FEED" preview /></div></dd>
            <dt className="text-gray-500">{tx('review.audience')}</dt>
            <dd>{form.countriesMode === 'ALL' ? tx('audience.all_countries') : form.countries.join(', ')} ·{' '}
              {form.pagesMode === 'ALL' ? tx('audience.all_pages') : form.pages.map((p: string) => tx(`pages.${p}`)).join(', ')}</dd>
            <dt className="text-gray-500">{tx('review.placements')}</dt><dd>{placements.map((p) => tx(`placements.${p}`)).join(', ') || '—'}</dd>
            <dt className="text-gray-500">{tx('review.budget')}</dt>
            <dd>{tx('review.budget_line', { budget: form.budget || '0.00', daily: form.daily_cap || tx('review.no_daily') })}</dd>
            <dt className="text-gray-500">{tx('review.schedule')}</dt>
            <dd>{form.startMode === 'approval' ? tx('budget.start_after_approval') : form.start.replace('T', ' ')} → {form.end ? form.end.replace('T', ' ') : '—'} ({form.tz})</dd>
            <dt className="text-gray-500">{tx('review.charges')}</dt>
            <dd>{tx('review.charges_line', { budget: form.budget || '0.00', price: selected.price_label || '—' })}</dd>
            <dt className="text-gray-500">{tx('review.funding')}</dt>
            <dd>{tx('review.credit_line', { credit: credit.toFixed(2) })}{shortfall ? <span className="ml-1 text-red-600">{tx('review.shortfall', { amount: shortfall })}</span> : null}
              {budgetLocked ? <span className="ml-1">{tx('review.already_funded')}</span> : null}</dd>
          </dl>
          {shortfall ? <AdCreditPurchase tx={tx} suggested={shortfall} fundingOpen={!!overview.funding_enabled && overview.pricing_state === 'CONFIGURED'}
            onPaid={() => { onChanged(); if (campaignRef.current) load(campaignRef.current.id) }} /> : null}
          <div className="rounded border border-gray-200 p-3 text-xs dark:border-gray-700">
            <p className="mb-1 font-medium">{tx('review.terms_title')}</p>
            <ul className="list-disc space-y-1 pl-5">
              {['terms_1', 'terms_2', 'terms_3', 'terms_4', 'terms_5'].map((k) => <li key={k}>{tx(`review.${k}`)}</li>)}
            </ul>
            <label className="mt-2 flex items-start gap-2 text-sm">
              <input type="checkbox" checked={terms} onChange={(e) => setTerms(e.target.checked)} className="mt-1" />
              {tx('review.accept_terms')}
            </label>
          </div>
          {blockers.length ? (
            <div data-testid="submit-blockers" className="rounded bg-amber-50 p-2 text-xs text-amber-800 dark:bg-amber-950/30 dark:text-amber-200">
              <p className="font-medium">{tx('review.cannot_submit_yet')}</p>
              <ul className="list-disc pl-5">{blockers.map((b) => <li key={b}>{b}</li>)}</ul>
            </div>
          ) : null}
          {submitError ? <p role="alert" className="text-sm text-red-600">{submitError}</p> : null}
          <button type="button" data-testid="submit-campaign" className="rounded bg-green-600 px-4 py-2 font-medium text-white disabled:opacity-50"
            disabled={blockers.length > 0 || submitting || locked} onClick={submit}>
            {submitting ? tx('review.submitting') : campaign?.status === 'CHANGES_REQUESTED' ? tx('review.resubmit') : tx('review.submit')}</button>
          <p className="text-xs text-gray-500">{tx('review.after_submit')}</p>
        </div>
      ) : null}

      <div className="flex flex-wrap items-center justify-between gap-2 border-t border-gray-100 pt-3 dark:border-gray-700">
        <button type="button" className="rounded border px-3 py-2 text-sm" onClick={async () => { await flush(); onExit() }}>{tx('wizard.save_exit')}</button>
        <div className="flex gap-2">
          {stepIndex > 0 ? <button type="button" className="rounded border px-3 py-2 text-sm" onClick={() => go(STEPS[stepIndex - 1])}>{tx('wizard.back')}</button> : null}
          {stepIndex < STEPS.length - 1 ? (
            <button type="button" data-testid="wizard-next" className="rounded bg-blue-600 px-4 py-2 text-sm text-white disabled:opacity-50"
              disabled={!form.name.trim()} title={!form.name.trim() ? tx('errors.name_first') : undefined}
              onClick={() => go(STEPS[stepIndex + 1])}>{tx('wizard.next')}</button>
          ) : null}
        </div>
      </div>
    </section>
  )
}

function SaveIndicator({ state, error, onRetry, onReload }: { state: SaveState; error: string; onRetry: () => void; onReload: () => void }) {
  const tx = useAdText()
  const tone = state === 'saved' ? 'text-green-700 dark:text-green-400' : state === 'error' || state === 'offline' || state === 'conflict'
    ? 'text-red-600' : 'text-gray-500'
  const text = { idle: tx('save.idle'), pending: tx('save.pending'), saving: tx('save.saving'), saved: tx('save.saved'),
    error: tx('save.error'), offline: tx('save.offline'), conflict: tx('save.conflict') }[state]
  return (
    <div data-testid="save-status" role="status" aria-live="polite" className={`text-xs ${tone}`}>
      <span>{text}</span>
      {error && (state === 'error' || state === 'pending') ? <span className="block">{error}</span> : null}
      {state === 'error' || state === 'offline' ? <button type="button" className="ml-2 rounded border px-2 py-0.5" onClick={onRetry}>{tx('common.retry')}</button> : null}
      {state === 'conflict' ? <button type="button" className="ml-2 rounded border px-2 py-0.5" onClick={onReload}>{tx('save.reload')}</button> : null}
    </div>
  )
}
