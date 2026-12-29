/**
 * Public pricing page (issue #475).
 *
 * The assertions are written against the shared plan source, not against
 * literals: every number the page shows must be the one in
 * `lib/billing/plans.json`, which the backend holds equal to `plans.py`
 * (`test_pricing_source_matches_plans.py`). A page that hard-coded a limit
 * would pass a literal test and drift silently — this one fails instead.
 */

import { render, screen, within } from '@testing-library/react';
import '@testing-library/jest-dom';
import PricingPage, { metadata } from '@/app/pricing/page';
import { COMPANY } from '@/lib/legal/company';
import {
  METRIC_LABELS,
  PLANS,
  UNLIMITED,
  annualPriceLabel,
  limitLabel,
  planFor,
  priceLabel,
  storageLabel,
  liveModelsLabel,
  type Metric,
} from '@/lib/billing/plans';

const METRICS = Object.keys(METRIC_LABELS) as Metric[];

describe('Pricing page', () => {
  it('has a heading and page metadata', () => {
    render(<PricingPage />);
    expect(screen.getByRole('heading', { level: 1, name: /pricing/i })).toBeInTheDocument();
    expect(metadata.title).toMatch(/pricing/i);
  });

  it('lists every tier with its price and every metered limit from the shared source (AC1, AC2)', () => {
    render(<PricingPage />);
    expect(PLANS.map((p) => p.tier)).toEqual(['free', 'pro', 'academic', 'team', 'enterprise']);
    for (const plan of PLANS) {
      const card = screen.getByRole('region', { name: plan.name });
      expect(within(card).getByText(priceLabel(plan))).toBeInTheDocument();
      for (const metric of METRICS) {
        const row = within(card).getByText(METRIC_LABELS[metric]).closest('li')!;
        expect(row).toHaveTextContent(limitLabel(plan.limits[metric]));
      }
      const storage = within(card).getByText('Storage').closest('li')!;
      expect(storage).toHaveTextContent(storageLabel(plan.storage_mb));
      const live = within(card).getByText('Live models').closest('li')!;
      expect(live).toHaveTextContent(liveModelsLabel(plan.live_models));
    }
  });

  it('labels storage in the unit people read', () => {
    expect(storageLabel(500)).toBe('500 MB');
    expect(storageLabel(10240)).toBe('10 GB');
    expect(storageLabel(51200)).toBe('50 GB');
    expect(storageLabel(UNLIMITED)).toBe('Unlimited');
  });

  it("states each plan's live models, the owner's numbers, Enterprise by arrangement", () => {
    render(<PricingPage />);
    const shown = PLANS.map((plan) => {
      const card = screen.getByRole('region', { name: plan.name });
      return within(card).getByText('Live models').closest('li')!.textContent;
    });
    expect(shown).toEqual([
      'Live models1',
      'Live models3',
      'Live models2',
      'Live models5',
      'Live modelsBy arrangement',
    ]);
  });

  it('shows Pro monthly and yearly, and only Pro has a yearly price', () => {
    render(<PricingPage />);
    const pro = planFor('pro');
    expect(annualPriceLabel(pro)).toBe(`$${pro.price_usd_per_year} / year`);
    const card = screen.getByRole('region', { name: /^pro$/i });
    expect(within(card).getByText(priceLabel(pro))).toBeInTheDocument();
    expect(within(card).getByText(`or ${annualPriceLabel(pro)}`)).toBeInTheDocument();
    expect(screen.getAllByText(/\/ year/)).toHaveLength(1);
    expect(card.className).toContain('border-primary');
  });

  it('renders each tier note under its price', () => {
    render(<PricingPage />);
    for (const plan of PLANS.filter((p) => p.note !== null)) {
      const card = screen.getByRole('region', { name: plan.name });
      expect(within(card).getByText(plan.note!)).toBeInTheDocument();
    }
    const team = screen.getByRole('region', { name: planFor('team').name });
    expect(within(team).getByText(/multiple users/i)).toBeInTheDocument();
  });

  it('sends Team visitors to sign in, landing on the billing page', () => {
    render(<PricingPage />);
    const team = screen.getByRole('region', { name: planFor('team').name });
    expect(within(team).getByRole('link', { name: /choose team/i })).toHaveAttribute(
      'href',
      `/auth/signin?callbackUrl=${encodeURIComponent('/settings/billing')}`,
    );
  });

  it('cannot sell Academic yet: no link, a plain "Available soon" (verification is not built)', () => {
    render(<PricingPage />);
    const card = screen.getByRole('region', { name: /^academic$/i });
    expect(within(card).queryByRole('link')).not.toBeInTheDocument();
    expect(within(card).queryByRole('button')).not.toBeInTheDocument();
    expect(within(card).getByText(/available soon/i)).toBeInTheDocument();
  });

  it('renders an unlimited limit as the word, never as -1', () => {
    render(<PricingPage />);
    const enterprise = planFor('enterprise');
    expect(Object.values(enterprise.limits)).toContain(UNLIMITED); // the case exists
    expect(screen.queryByText(/-1/)).not.toBeInTheDocument();
    expect(screen.getAllByText(/^unlimited$/i).length).toBeGreaterThan(0);
  });

  it('sells Enterprise by contact, never a price (ADR-003 AC3)', () => {
    render(<PricingPage />);
    const card = screen.getByRole('region', { name: /^enterprise$/i });
    expect(within(card).queryByText(/\$/)).not.toBeInTheDocument();
    expect(within(card).getByRole('link', { name: /contact us/i })).toHaveAttribute(
      'href',
      expect.stringContaining(`mailto:${COMPANY.supportEmail}`),
    );
  });

  it('sends Free and Pro visitors to sign in, Pro landing on the billing page', () => {
    render(<PricingPage />);
    const free = screen.getByRole('region', { name: /^free$/i });
    expect(within(free).getByRole('link', { name: /get started/i })).toHaveAttribute('href', '/auth/signin');
    const pro = screen.getByRole('region', { name: /^pro$/i });
    expect(within(pro).getByRole('link', { name: /upgrade to pro/i })).toHaveAttribute(
      'href',
      expect.stringMatching(/^\/auth\/signin\?callbackUrl=/),
    );
  });

  it('states plainly what happens at a limit: refused with a 402, not queued, no overage (AC4)', () => {
    render(<PricingPage />);
    const section = screen
      .getByRole('heading', { name: /what happens when you reach a limit/i })
      .closest('section')!;
    expect(section).toHaveAttribute('id', 'limits');
    const text = section.textContent ?? '';
    expect(text).toMatch(/402/);
    expect(text).toMatch(/refused/i);
    expect(text).toMatch(/not queued|nothing is queued/i);
    expect(text).toMatch(/no overage|never charged more|not billed as overage/i);
    expect(text).toMatch(/calendar month/i);
  });

  it('links the terms and the refund policy, with the published refund window', () => {
    render(<PricingPage />);
    expect(screen.getByRole('link', { name: /refund policy/i })).toHaveAttribute('href', '/legal/terms#refunds');
    expect(screen.getByRole('link', { name: /terms of service/i })).toHaveAttribute('href', '/legal/terms');
    expect(screen.getByText(new RegExp(`${COMPANY.refundWindowDays}-day`, 'i'))).toBeInTheDocument();
    expect(screen.getByText(/renew monthly or yearly, depending on the billing interval/i)).toBeInTheDocument();
  });
});
