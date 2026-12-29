import React from 'react'
import { render, screen, waitFor, fireEvent } from '@testing-library/react'
import '@testing-library/jest-dom'
import BillingSettingsPage from '@/app/settings/billing/page'
import { UNLIMITED } from '@/lib/services/billing'
import { annualPriceLabel, planFor, priceLabel } from '@/lib/billing/plans'

/**
 * Plan & usage page (#365).
 *
 * The states worth pinning are the ones a user actually lands in:
 *
 * - Stripe not configured — which is what the free invite-only beta runs on, and
 *   is NOT an error. Showing an upgrade button that cannot work would be worse.
 * - unlimited (-1) — must render as "unlimited", not as a 0-width bar or "-1".
 * - an entitled plan — offers "Manage", not "Upgrade".
 */
jest.mock('@/lib/auth-helpers', () => ({
  getAuthToken: jest.fn().mockResolvedValue('tok'),
}))

// jest.setup's global next-auth mock returns a plain object from a plain arrow,
// so it cannot be varied per test. This suite needs to drive the session through
// loading / unauthenticated / authenticated, so it replaces it with a jest.fn.
const mockUseSession = jest.fn()
jest.mock('next-auth/react', () => ({
  useSession: () => mockUseSession(),
}))

const AUTHENTICATED = {
  data: { user: { id: 'mock-user-id', email: 'test@example.com' } },
  status: 'authenticated' as const,
}

const status = (overrides: object = {}) => ({
  configured: true,
  tier: 'free' as const,
  status: null,
  cancel_at_period_end: false,
  current_period_end: null,
  usage: { training_runs: 2, predictions: 50, uploads: 1 },
  limits: { training_runs: 10, predictions: 1000, uploads: 20 },
  ...overrides,
})

const mockStatus = (body: object) => {
  global.fetch = jest.fn().mockResolvedValue({
    ok: true,
    status: 200,
    json: jest.fn().mockResolvedValue(body),
  })
}

describe('Plan & usage', () => {
  beforeEach(() => {
    mockUseSession.mockReturnValue(AUTHENTICATED)
  })

  it('shows loading, not an error, while the session is resolving', () => {
    // `enabled: !!userId` means `loading` is FALSE before auth settles, so the
    // error branch would otherwise claim billing is unavailable on every load
    // until the session arrives (#365 review).
    mockUseSession.mockReturnValue({ data: null, status: 'loading' })
    mockStatus(status())

    render(<BillingSettingsPage />)

    expect(screen.getByText(/loading billing/i)).toBeInTheDocument()
    expect(screen.queryByText(/billing unavailable/i)).not.toBeInTheDocument()
  })

  it('asks an unauthenticated visitor to sign in', () => {
    mockUseSession.mockReturnValue({ data: null, status: 'unauthenticated' })
    mockStatus(status())

    render(<BillingSettingsPage />)

    expect(screen.getByText(/sign in to view your plan/i)).toBeInTheDocument()
  })

  it('renders the tier and the metered usage', async () => {
    mockStatus(status())

    render(<BillingSettingsPage />)

    await waitFor(() => expect(screen.getByText('Free')).toBeInTheDocument())
    expect(screen.getByText(/Training runs/)).toBeInTheDocument()
    expect(screen.getByText(/2 \/ 10/)).toBeInTheDocument()
  })

  it('says paid plans are off rather than offering a dead button', async () => {
    // The free invite-only beta configuration. Not an error state.
    mockStatus(status({ configured: false }))

    render(<BillingSettingsPage />)

    await waitFor(() =>
      expect(screen.getByText(/not enabled on this deployment/i)).toBeInTheDocument()
    )
    expect(screen.queryByRole('button', { name: /upgrade/i })).not.toBeInTheDocument()
  })

  it('offers an upgrade on the free tier when billing is configured', async () => {
    mockStatus(status())

    render(<BillingSettingsPage />)

    await waitFor(() =>
      expect(screen.getByRole('button', { name: /upgrade to pro/i })).toBeInTheDocument()
    )
  })

  // #475 AC3: the price is stated on the button that sends the customer to
  // Stripe, from the same source the public pricing page renders, with a link
  // to compare plans before committing.
  it('states the Pro price on the upgrade path and links to the pricing page', async () => {
    mockStatus(status())

    render(<BillingSettingsPage />)

    const button = await screen.findByRole('button', { name: /upgrade to pro/i })
    expect(button).toHaveTextContent(priceLabel(planFor('pro')))
    expect(screen.getByRole('link', { name: /compare plans/i })).toHaveAttribute('href', '/pricing')
  })

  it('lets a free user choose Pro monthly, Pro yearly or Team, and shows Academic as not yet available', async () => {
    mockStatus(status())

    render(<BillingSettingsPage />)

    const monthly = await screen.findByRole('button', { name: /upgrade to pro/i })
    expect(monthly).toHaveTextContent(priceLabel(planFor('pro')))
    expect(screen.getByRole('button', { name: /pro, billed yearly/i })).toHaveTextContent(
      annualPriceLabel(planFor('pro'))!
    )
    expect(screen.getByRole('button', { name: /choose team/i })).toHaveTextContent(
      priceLabel(planFor('team'))
    )
    // This deployment does not sell Academic yet (its checkout answers 403): no button.
    expect(screen.queryByRole('button', { name: /academic/i })).not.toBeInTheDocument()
    expect(screen.getByTestId('academic-soon')).toHaveTextContent(/available soon/i)
    expect(screen.getByText(/renew monthly or yearly/i)).toBeInTheDocument()
  })

  it('tells a free user without a verified university address how to qualify where Academic is sold', async () => {
    mockStatus(status({ academic_open: true, academic_eligible: false }))

    render(<BillingSettingsPage />)

    const offer = await screen.findByTestId('academic-verify')
    expect(offer).toHaveTextContent(/sign in with your university google account/i)
    expect(screen.getByRole('link', { name: /@/ })).toHaveAttribute(
      'href',
      expect.stringMatching(/^mailto:.*subject=Academic%20plan$/),
    )
    expect(screen.queryByRole('button', { name: /academic/i })).not.toBeInTheDocument()
  })

  it('checks out Academic monthly for a verified university address where it is sold', async () => {
    mockStatus(status({ academic_open: true, academic_eligible: true }))
    render(<BillingSettingsPage />)
    const button = await screen.findByRole('button', { name: /choose academic/i })
    expect(button).toHaveTextContent(priceLabel(planFor('academic')))

    const checkout = jest.fn().mockResolvedValue({ ok: false, status: 503, json: jest.fn().mockResolvedValue({}) })
    global.fetch = checkout
    fireEvent.click(button)

    await waitFor(() => expect(checkout).toHaveBeenCalled())
    expect(JSON.parse(checkout.mock.calls[0][1].body)).toMatchObject({ tier: 'academic', interval: 'month' })
  })

  it('offers no Academic checkout to an eligible account where Academic is not sold', async () => {
    mockStatus(status({ academic_open: false, academic_eligible: true }))

    render(<BillingSettingsPage />)

    expect(await screen.findByTestId('academic-soon')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /academic/i })).not.toBeInTheDocument()
  })

  it.each([
    [/upgrade to pro/i, 'pro', 'month'],
    [/pro, billed yearly/i, 'pro', 'year'],
    [/choose team/i, 'team', 'month'],
  ])('checks out %s as tier %s, interval %s', async (name, tier, interval) => {
    mockStatus(status())
    render(<BillingSettingsPage />)
    const button = await screen.findByRole('button', { name })

    const checkout = jest.fn().mockResolvedValue({
      ok: false,
      status: 503,
      json: jest.fn().mockResolvedValue({}),
    })
    global.fetch = checkout
    fireEvent.click(button)

    await waitFor(() => expect(checkout).toHaveBeenCalled())
    const [url, init] = checkout.mock.calls[0]
    expect(url).toMatch(/\/billing\/checkout$/)
    expect(JSON.parse(init.body)).toMatchObject({ tier, interval })
  })

  it.each(['academic', 'team'] as const)('renders a %s subscriber by name, with the portal', async (tier) => {
    mockStatus(status({ tier, status: 'active' }))

    render(<BillingSettingsPage />)

    expect(await screen.findByText(planFor(tier).name)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /manage subscription/i })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /upgrade|choose/i })).not.toBeInTheDocument()
  })

  // #474 AC3: ENTERPRISE is sold sales-led, not self-serve. The tier must not be
  // dead on the page: a contact link, never a checkout button.
  it('points at sales for Enterprise instead of a dead tier', async () => {
    mockStatus(status())

    render(<BillingSettingsPage />)

    const link = await screen.findByRole('link', { name: /contact us/i })
    expect(link).toHaveAttribute('href', expect.stringMatching(/^mailto:/))
    expect(screen.queryByRole('button', { name: /enterprise/i })).not.toBeInTheDocument()
  })

  // #473 AC5: the checkout surface has to carry the terms the charge is made
  // under. This is the page that sends the customer to Stripe.
  it('shows the terms and refund policy alongside the upgrade button', async () => {
    mockStatus(status())

    render(<BillingSettingsPage />)

    await waitFor(() =>
      expect(screen.getByRole('button', { name: /upgrade to pro/i })).toBeInTheDocument()
    )
    expect(screen.getByRole('link', { name: /terms of service/i })).toHaveAttribute(
      'href',
      '/legal/terms'
    )
    expect(screen.getByRole('link', { name: /refund policy/i })).toHaveAttribute(
      'href',
      '/legal/terms#refunds'
    )
  })

  it('offers management, not an upgrade, on a paid tier', async () => {
    mockStatus(status({ tier: 'pro', status: 'active' }))

    render(<BillingSettingsPage />)

    await waitFor(() =>
      expect(screen.getByRole('button', { name: /manage subscription/i })).toBeInTheDocument()
    )
    expect(screen.queryByRole('button', { name: /upgrade/i })).not.toBeInTheDocument()
  })

  it('renders an unlimited quota as unlimited, not as -1', async () => {
    mockStatus(
      status({
        tier: 'enterprise',
        status: 'active',
        limits: { training_runs: UNLIMITED, predictions: UNLIMITED, uploads: UNLIMITED },
      })
    )

    render(<BillingSettingsPage />)

    await waitFor(() => expect(screen.getAllByText(/unlimited/i).length).toBeGreaterThan(0))
    expect(screen.queryByText(/-1/)).not.toBeInTheDocument()
    // No bar to draw when there is no ceiling.
    expect(screen.queryAllByRole('progressbar')).toHaveLength(0)
    // Already on Enterprise: nothing to contact sales about (#474).
    expect(screen.queryByRole('link', { name: /contact us/i })).not.toBeInTheDocument()
  })

  it('surfaces a failure instead of rendering an empty plan', async () => {
    global.fetch = jest.fn().mockResolvedValue({
      ok: false,
      status: 503,
      json: jest.fn().mockResolvedValue({}),
    })

    render(<BillingSettingsPage />)

    await waitFor(() =>
      expect(screen.getByText(/failed to load billing status/i)).toBeInTheDocument()
    )
    expect(screen.getByRole('button', { name: /try again/i })).toBeInTheDocument()
  })

  it('reports a checkout failure rather than leaving the button spinning', async () => {
    mockStatus(status())

    render(<BillingSettingsPage />)
    await waitFor(() => screen.getByRole('button', { name: /upgrade to pro/i }))

    global.fetch = jest.fn().mockResolvedValue({
      ok: false,
      status: 503,
      json: jest.fn().mockResolvedValue({}),
    })

    fireEvent.click(screen.getByRole('button', { name: /upgrade to pro/i }))

    await waitFor(() => expect(screen.getByText(/HTTP 503/)).toBeInTheDocument())
    // Back to actionable, not stuck on "Redirecting…".
    expect(screen.getByRole('button', { name: /upgrade to pro/i })).toBeEnabled()
  })
})
