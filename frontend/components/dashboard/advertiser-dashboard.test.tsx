import { beforeEach, describe, expect, it, vi } from 'vitest'
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'

const { requestMock, postMock } = vi.hoisted(() => ({ requestMock: vi.fn(), postMock: vi.fn() }))
vi.mock('@/lib/api', () => ({ default: { request: requestMock, post: postMock }, apiService: {} }))

import { LanguageProvider } from '@/contexts/language-context'
import { AdvertiserDashboard, estimateImpressions } from './advertiser-dashboard'
import { campaignPatch, fieldProblems, formFrom, isHttpsUrl } from './ad-campaign-wizard'
import { cropRect, outputSize } from './ad-image-cropper'

const ui = (node: React.ReactNode) => render(<LanguageProvider>{node}</LanguageProvider>)

const CREATIVE = {
  id: 3, headline: 'Hello', body: 'Body', display_name: 'Acme', cta_code: 'SHOP_NOW', cta_label: 'Shop now',
  destination_url: 'https://www.example.com/x', destination_domain: 'example.com', image_url: null,
  review_status: 'REJECTED', review_note: '', review_issues: [{ category: 'COPY', note: 'Typo in headline' }],
  image: null, compatibility: null, supersedes_creative_id: null, serving: false, edit_version: 2, missing_for_review: [],
}
const CAMPAIGN = {
  id: 7, name: 'Spring', status: 'CHANGES_REQUESTED', display_status: 'CHANGES_REQUIRED', funding: 'FUNDED',
  package: 'cpm', budget_total: '10.00', daily_cap: null, cpm_rate_usd: '0.5000', estimated_impressions: 20000,
  estimated_remaining_impressions: 20000, spent: '0.00', remaining_budget: '10.00', delivery_progress_percent: '0.0',
  served_impressions: 0, valid_impressions: 0, invalid_events: 0, clicks: 0, review_note: 'Use a clearer headline',
  review_issues: [{ category: 'MEDIA', note: 'Image is blurry' }], placements: ['IN_FEED'], daily: [], by_placement: [],
  schedule: { timezone: 'Africa/Nairobi', starts_after_approval: true, end_at_local: '2027-01-10T18:00:00+03:00' },
  targeting: { countries_mode: 'ALL', countries: [], page_types_mode: 'ALL', page_types: [] },
  non_delivery_reasons: [], creatives: [CREATIVE], edit_version: 4, budget: { available_credit: '5.00' },
}
const DRAFT = {
  ...CAMPAIGN, id: 8, name: 'Autumn', status: 'DRAFT', display_status: 'AWAITING_FUNDS', funding: 'NOT_FUNDED',
  review_note: null, review_issues: [], creatives: [],
}
const OVERVIEW = {
  pricing_state: 'CONFIGURED', cpm_rate_usd: '0.5000', min_campaign_budget_usd: '10.00', campaigns_enabled: true,
  funding_enabled: true, available_credit: '5.00', credit_in_campaigns: '10.00', packages: [], campaigns: [CAMPAIGN, DRAFT],
}
const PKG = (code: string, name: string, extra = {}) => ({
  code, name, price: '0.50', minimum_rate: '0.50', price_label: `0.50 USD per unit of ${code}`, billing_unit: 'unit',
  billable_event: `event of ${code}`, minimum_budget: '10.00', supported_media: ['IMAGE'],
  supported_placements: ['IN_FEED', 'SIDEBAR', 'IN_CONTENT'], can_draft: true, purchasable: true, disabled_reason: null, ...extra,
})
const CATALOG = {
  packages: [PKG('cpm', 'Standard CPM'), PKG('daily_city', 'Daily City', { booking: 'CITY' })],
  objectives: [{ code: 'WEBSITE_TRAFFIC', label: 'Website traffic' }, { code: 'BRAND_AWARENESS', label: 'Brand awareness' }],
  cta_presets: [{ code: 'LEARN_MORE', label: 'Learn more' }, { code: 'SHOP_NOW', label: 'Shop now' }],
  countries: [{ code: 'KE', name: 'Kenya' }, { code: 'UG', name: 'Uganda' }, { code: 'FR', name: 'France' }],
  country_groups: [{ name: 'Africa', countries: ['KE', 'UG'], regions: [{ name: 'East Africa', countries: ['KE', 'UG'] }] }],
  page_types: [{ code: 'FEED', rendered: true, placements: ['SIDEBAR', 'IN_FEED'] },
    { code: 'CONTEST_ENTRY', rendered: true, placements: ['SIDEBAR', 'IN_CONTENT'] },
    { code: 'DISCOVERY', rendered: false, placements: ['SIDEBAR', 'IN_FEED'] }],
  budget: { available_credit: '5.00' }, launch: 'Delivery starts automatically once MyHigh5 approves the campaign.',
}

type Call = { method: string; url: string; data?: any }
let calls: Call[] = []
let override: ((c: Call) => any) | null = null

function respond(config: Call) {
  calls.push({ method: config.method, url: config.url, data: config.data })
  const custom = override?.(config)
  if (custom) return custom
  const url = config.url
  if (url.endsWith('/advertiser/overview')) return { status: 200, data: OVERVIEW }
  if (url.endsWith('/advertiser/catalog')) return { status: 200, data: CATALOG }
  if (url.includes('/advertiser/estimate')) return { status: 200, data: { units: 20000, unit: 'valid viewable impressions' } }
  if (config.method === 'get' && url.endsWith('/advertiser/campaigns/7')) return { status: 200, data: CAMPAIGN }
  if (config.method === 'get' && url.endsWith('/advertiser/campaigns/8')) return { status: 200, data: DRAFT }
  if (config.method === 'post' && url.endsWith('/advertiser/campaigns')) {
    return { status: 200, data: { ...DRAFT, id: 21, name: config.data.name, edit_version: 0, display_status: 'DRAFT' } }
  }
  if (config.method === 'patch' && /\/advertiser\/campaigns\/\d+$/.test(url)) {
    return { status: 200, data: { ...DRAFT, id: Number(url.split('/').pop()), edit_version: (config.data.expected_version ?? 0) + 1 } }
  }
  if (config.method === 'post' && url.endsWith('/creatives')) {
    return { status: 200, data: { ...CREATIVE, id: 31, review_status: 'DRAFT', edit_version: 0, ...config.data } }
  }
  if (config.method === 'patch' && url.includes('/creatives/')) {
    return { status: 200, data: { ...CREATIVE, id: 31, review_status: 'DRAFT', ...config.data, edit_version: (config.data.expected_version ?? 0) + 1 } }
  }
  if (url.includes('/duplicate')) return { status: 200, data: { ...DRAFT, id: 44, name: 'Spring (copy)' } }
  if (url.includes('/daily-report')) return { status: 200, data: { daily: [], activity: [], adjustments: [], reconciliation: { ok: true, campaign_spent: '0', sum_of_days: '0' } } }
  return { status: 200, data: { ...CAMPAIGN } }
}

beforeEach(() => {
  calls = []
  override = null
  localStorage.clear()
  window.history.replaceState(null, '', '/dashboard/advertise')
  requestMock.mockReset()
  requestMock.mockImplementation(async (config) => respond(config))
  postMock.mockReset()
})

async function typeAndSave(label: string, value: string) {
  fireEvent.change(screen.getByLabelText(label), { target: { value } })
  await act(async () => { await new Promise((r) => setTimeout(r, 900)) })
}

describe('helpers', () => {
  it('estimates the theoretical impressions exactly', () => {
    expect(estimateImpressions('10', '0.50')).toBe(20000)
    expect(estimateImpressions('', '0.50')).toBeNull()
  })

  it('crops without distortion and never upscales', () => {
    expect(cropRect(3000, 2000, '1:1', 1, 50, 50)).toEqual({ x: 500, y: 0, w: 2000, h: 2000 })
    expect(cropRect(1000, 2000, '6:5', 1, 0, 100)).toEqual({ x: 0, y: 1167, w: 1000, h: 833 })
    expect(outputSize(4000, 3200)).toEqual({ w: 2000, h: 1600 })
    expect(outputSize(800, 600)).toEqual({ w: 800, h: 600 })
  })

  it('validates like the server and only sends valid changed fields', () => {
    const f = { ...formFrom(null, null, 'UTC'), name: 'X', budget: '5', destination_url: 'http://x.com', headline: 'Go' }
    const p = fieldProblems(f, { minBudget: '10.00', minRate: '0.5', pkg: 'cpm' })
    expect(p).toMatchObject({ budget: 'errors.budget_minimum', destination_url: 'errors.https' })
    expect(p.headline).toBeUndefined()                              // a two-letter title is fine
    const body = campaignPatch({ ...f, daily_cap: '' }, new Set(['name', 'budget', 'daily_cap']), p, 'cpm')
    expect(body).toEqual({ name: 'X', clear: ['daily_cap'] })      // invalid budget held back, empty limit cleared
    expect(isHttpsUrl('https://shop.example/a')).toBe(true)
    expect(isHttpsUrl('https://localhost')).toBe(false)
  })
})

describe('AdvertiserDashboard', () => {
  it('lists campaigns with clear statuses, unfinished drafts and reviewer notes', async () => {
    ui(<AdvertiserDashboard />)
    expect(await screen.findByTestId('campaign-status-7')).toHaveTextContent('Changes required')
    expect(screen.getByTestId('campaign-status-8')).toHaveTextContent('Awaiting payment')
    const drafts = screen.getByTestId('resume-drafts')
    expect(within(drafts).getByText('Autumn')).toBeInTheDocument()
    expect(screen.getByTestId('campaign-note-7')).toHaveTextContent('Use a clearer headline')
    expect(screen.getByTestId('campaign-note-7')).toHaveTextContent('Image: Image is blurry')
  })

  it('shows an empty state when there are no campaigns', async () => {
    override = (c) => (c.url.endsWith('/advertiser/overview') ? { status: 200, data: { ...OVERVIEW, campaigns: [] } } : null)
    ui(<AdvertiserDashboard />)
    expect(await screen.findByTestId('empty-campaigns')).toHaveTextContent('You have no campaigns yet')
  })

  it('cancels only after an inline confirmation (no browser dialog)', async () => {
    const confirmSpy = vi.spyOn(window, 'confirm')
    ui(<AdvertiserDashboard />)
    const card = await screen.findByTestId('campaign-7')
    fireEvent.click(within(card).getByText('Cancel campaign'))
    expect(calls.some((c) => c.url.endsWith('/7/cancel'))).toBe(false)
    fireEvent.click(within(card).getByText('Confirm'))
    await waitFor(() => expect(calls.some((c) => c.method === 'post' && c.url.endsWith('/7/cancel'))).toBe(true))
    expect(confirmSpy).not.toHaveBeenCalled()
  })

  it('duplicates with an idempotency key and opens the copy', async () => {
    ui(<AdvertiserDashboard />)
    const card = await screen.findByTestId('campaign-7')
    fireEvent.click(within(card).getByText('Duplicate'))
    await waitFor(() => expect(calls.find((c) => c.url.endsWith('/7/duplicate'))?.data.client_key).toMatch(/^dup-/))
    expect(await screen.findByTestId('campaign-wizard')).toBeInTheDocument()
    expect(window.location.search).toContain('campaign=44')
  })
})

describe('CampaignWizard', () => {
  it('creates the draft once from the name, then shows the image, title and description fields', async () => {
    ui(<AdvertiserDashboard />)
    fireEvent.click(await screen.findByTestId('create-campaign'))
    await typeAndSave('Campaign name (private)', 'Holiday promo')
    const creates = calls.filter((c) => c.method === 'post' && c.url.endsWith('/advertiser/campaigns'))
    expect(creates).toHaveLength(1)
    expect(creates[0].data).toMatchObject({ name: 'Holiday promo', package: 'cpm' })
    expect(creates[0].data.client_key).toMatch(/^camp-/)
    expect(screen.getByTestId('save-status')).toHaveTextContent('All changes saved')
    expect(screen.queryByTestId('package-card-daily_city')).toBeNull()  // booking packages are not built here
    fireEvent.click(screen.getByTestId('wizard-next'))
    // The reported defect: these were missing while creating a campaign.
    expect(await screen.findByTestId('image-section')).toHaveTextContent('Upload image')
    expect(screen.getByLabelText('Ad title')).toBeInTheDocument()
    expect(screen.getByLabelText('Ad description')).toBeInTheDocument()
    expect(screen.getByLabelText('Destination URL')).toBeInTheDocument()
    expect(screen.getByLabelText('Button')).toBeInTheDocument()
    expect(window.location.search).toContain('campaign=21')
  })

  it('autosaves the creative, counts characters, rejects non-HTTPS URLs locally and shows a live preview', async () => {
    window.history.replaceState(null, '', '/dashboard/advertise?campaign=8&step=creative')
    ui(<AdvertiserDashboard />)
    await screen.findByLabelText('Ad title')
    await typeAndSave('Ad title', 'Go')
    const create = calls.find((c) => c.method === 'post' && c.url.endsWith('/8/creatives'))
    expect(create?.data).toMatchObject({ headline: 'Go', client_key: 'cr-8-main' })
    expect(screen.getAllByTestId('char-counter')[0]).toHaveTextContent('2/40')
    await typeAndSave('Destination URL', 'http://insecure.example')
    expect(screen.getByText('Enter a full address starting with https://')).toBeInTheDocument()
    expect(calls.some((c) => c.data?.destination_url === 'http://insecure.example')).toBe(false)
    expect(screen.getByTestId('save-status')).toHaveTextContent('Some fields are not saved yet')
    await typeAndSave('Destination URL', 'https://shop.example/offer')
    const patch = calls.filter((c) => c.method === 'patch' && c.url.includes('/8/creatives/31')).pop()
    expect(patch?.data).toMatchObject({ destination_url: 'https://shop.example/offer', expected_version: 0 })
    expect(within(screen.getByTestId('live-preview')).getByText('Go')).toBeInTheDocument()
    expect(within(screen.getByTestId('live-preview')).getByText('Sponsored')).toBeInTheDocument()
  })

  it('refuses a file that is not an image before uploading', async () => {
    window.history.replaceState(null, '', '/dashboard/advertise?campaign=8&step=creative')
    ui(<AdvertiserDashboard />)
    const input = await screen.findByLabelText('Upload image')
    fireEvent.change(input, { target: { files: [new File(['<svg/>'], 'x.svg', { type: 'image/svg+xml' })] } })
    expect(await screen.findByText('Use a JPG, PNG or WebP image.')).toBeInTheDocument()
    expect(calls.some((c) => c.url.includes('/image'))).toBe(false)
  })

  it('reports an edit conflict instead of overwriting, and offers a reload', async () => {
    window.history.replaceState(null, '', '/dashboard/advertise?campaign=8&step=campaign')
    override = (c) => (c.method === 'patch' ? { status: 409, data: { detail: { code: 'EDIT_CONFLICT', message: 'changed' } } } : null)
    ui(<AdvertiserDashboard />)
    await screen.findByLabelText('Campaign name (private)')
    await typeAndSave('Campaign name (private)', 'Renamed')
    expect(screen.getByTestId('save-status')).toHaveTextContent('changed in another window or device')
    expect(screen.getByText('Load the latest version')).toBeInTheDocument()
  })

  it('keeps unsaved changes when the connection drops and restores them after a refresh', async () => {
    window.history.replaceState(null, '', '/dashboard/advertise?campaign=8&step=campaign')
    override = (c) => {
      if (c.method === 'patch') throw new Error('Network Error')
      return null
    }
    const first = ui(<AdvertiserDashboard />)
    await screen.findByLabelText('Campaign name (private)')
    await typeAndSave('Campaign name (private)', 'Offline edit')
    expect(screen.getByTestId('save-status')).toHaveTextContent('Connection lost. Please retry.')
    expect(JSON.parse(localStorage.getItem('mh5-adv-pending-8') || '{}').form.name).toBe('Offline edit')
    first.unmount()
    override = null
    ui(<AdvertiserDashboard />)                                       // page reopened, connection back
    expect(await screen.findByDisplayValue('Offline edit')).toBeInTheDocument()
    await act(async () => { await new Promise((r) => setTimeout(r, 900)) })
    const patch = calls.filter((c) => c.method === 'patch' && c.url.endsWith('/campaigns/8')).pop()
    expect(patch?.data).toMatchObject({ name: 'Offline edit', expected_version: 4 })
  })

  it('previews desktop and mobile; the sidebar is desktop-only', async () => {
    window.history.replaceState(null, '', '/dashboard/advertise?campaign=7&step=preview')
    override = (c) => (c.method === 'get' && c.url.endsWith('/advertiser/campaigns/7')
      ? { status: 200, data: { ...CAMPAIGN, placements: ['IN_FEED', 'SIDEBAR'] } } : null)
    ui(<AdvertiserDashboard />)
    const desktop = await screen.findByTestId('preview-desktop')
    expect(within(desktop).getAllByTestId('ad-preview')).toHaveLength(2)
    fireEvent.click(screen.getByText('Mobile'))
    const mobile = screen.getByTestId('preview-mobile')
    expect(within(mobile).getAllByTestId('ad-preview')).toHaveLength(1)
    expect(mobile).toHaveTextContent('Sponsored')
    expect(mobile).toHaveTextContent('desktop screens only')
  })

  it('lists what blocks submission, needs the terms, and submits once', async () => {
    window.history.replaceState(null, '', '/dashboard/advertise?campaign=8&step=review')
    override = (c) => (c.method === 'get' && c.url.endsWith('/advertiser/campaigns/8')
      ? { status: 200, data: { ...DRAFT, budget_total: '20.00', budget: { available_credit: '25.00' },
        schedule: { timezone: 'UTC', starts_after_approval: true, end_at_local: '2027-03-01T00:00:00+00:00' },
        creatives: [{ ...CREATIVE, review_status: 'DRAFT', missing_for_review: [] }] } } : null)
    ui(<AdvertiserDashboard />)
    const blockers = await screen.findByTestId('submit-blockers')
    expect(blockers).toHaveTextContent('Accept the advertising terms')
    expect(screen.getByTestId('submit-campaign')).toBeDisabled()
    fireEvent.click(screen.getByLabelText('I confirm that my ad follows these terms.'))
    await waitFor(() => expect(screen.getByTestId('submit-campaign')).not.toBeDisabled())
    fireEvent.click(screen.getByTestId('submit-campaign'))
    fireEvent.click(screen.getByTestId('submit-campaign'))
    await waitFor(() => expect(calls.filter((c) => c.url.endsWith('/8/submit'))).toHaveLength(1))
    expect(await screen.findByText(/submitted for review/)).toBeInTheDocument()
  })

  it('offers credit when the budget is above the available credit', async () => {
    window.history.replaceState(null, '', '/dashboard/advertise?campaign=8&step=review')
    override = (c) => (c.method === 'get' && c.url.endsWith('/advertiser/campaigns/8')
      ? { status: 200, data: { ...DRAFT, budget_total: '20.00', budget: { available_credit: '5.00' } } } : null)
    ui(<AdvertiserDashboard />)
    expect(await screen.findByTestId('submit-blockers')).toHaveTextContent('Add 15.00 USD of advertiser credit')
    expect(screen.getByTestId('ad-credit-purchase')).toBeInTheDocument()
  })
})
