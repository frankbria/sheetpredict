import type { Metadata } from 'next'
import type React from 'react'
import Link from 'next/link'
import { PublicNav } from '@/components/PublicNav'
import { COMPANY } from '@/lib/legal/company'
import {
  METRIC_LABELS,
  PERIOD,
  PLANS,
  annualPriceLabel,
  limitLabel,
  liveModelsLabel,
  priceLabel,
  storageLabel,
  type Metric,
  type Plan,
  type PlanTier,
} from '@/lib/billing/plans'

/**
 * Public pricing page (issue #475).
 *
 * Reachable without an account (an exact-path exemption in middleware.ts), so a
 * prospective customer sees the price and the limits before entering payment
 * details. Every number comes from `lib/billing/plans.json`, which the backend
 * suite holds equal to `plans.py` — this page states nothing enforcement does
 * not implement. ENTERPRISE is sales-led (ADR-003 AC3): a contact link, never a
 * price.
 */

export const metadata: Metadata = {
  title: `Pricing | ${COMPANY.serviceName}`,
  description: `Plans and limits for the hosted ${COMPANY.serviceName} service: what each tier costs, what it includes, and what happens at a limit.`,
}

const METRICS = Object.keys(METRIC_LABELS) as Metric[]

/** The rows a card lists: the four metered quotas, then storage and live models. */
function planRows(plan: Plan): { label: string; value: string }[] {
  return [
    ...METRICS.map((metric) => ({ label: METRIC_LABELS[metric], value: limitLabel(plan.limits[metric]) })),
    { label: 'Storage', value: storageLabel(plan.storage_mb) },
    { label: 'Live models', value: liveModelsLabel(plan.live_models) },
  ]
}

/** The yearly price as a list of zero or one, for a tier sold yearly too. */
const yearlyPrices = (plan: Plan): string[] => [annualPriceLabel(plan)].filter((p) => p !== null)

/** The note as a list of zero or one. */
const notes = (plan: Plan): string[] => [plan.note].filter((n) => n !== null)

/** Pro is the highlighted card. */
const BORDER: Record<PlanTier, string> = {
  free: 'border-border',
  pro: 'border-primary',
  academic: 'border-border',
  team: 'border-border',
  enterprise: 'border-border',
}

function TierCard({ plan }: { plan: Plan }) {
  const headingId = `plan-${plan.tier}`
  return (
    <section
      aria-labelledby={headingId}
      className={`flex flex-col rounded-lg border bg-card p-6 text-card-foreground shadow-sm ${BORDER[plan.tier]}`}
    >
      <h2 id={headingId} className="text-lg font-semibold">
        {plan.name}
      </h2>
      <p className="mt-2 text-2xl font-bold">{priceLabel(plan)}</p>
      {yearlyPrices(plan).map((price) => (
        <p key={price} className="mt-1 text-sm font-medium text-muted-foreground">
          {`or ${price}`}
        </p>
      ))}
      {notes(plan).map((note) => (
        <p key={note} className="mt-2 text-sm text-muted-foreground">
          {note}
        </p>
      ))}
      <ul className="mt-6 flex-1 space-y-2 text-sm">
        {planRows(plan).map((row) => (
          <li key={row.label} className="flex items-baseline justify-between gap-4">
            <span className="text-muted-foreground">{row.label}</span>
            <span className="font-medium tabular-nums">{row.value}</span>
          </li>
        ))}
      </ul>
      {TIER_ACTIONS[plan.tier]}
    </section>
  )
}

const CTA =
  'mt-6 inline-flex items-center justify-center rounded-md px-4 py-2 text-sm font-medium transition-all focus-visible:outline-none focus-visible:ring-[3px] focus-visible:ring-ring'
const SIGN_IN_TO_BILLING = `/auth/signin?callbackUrl=${encodeURIComponent('/settings/billing')}`

/**
 * What each card offers. Academic cannot be bought yet: the university sign-in
 * that verifies it is not built, and the backend refuses its checkout (403).
 */
const TIER_ACTIONS: Record<PlanTier, React.ReactNode> = {
  free: (
    <Link href="/auth/signin" className={`${CTA} border border-border bg-background hover:bg-muted`}>
      Get started
    </Link>
  ),
  pro: (
    <Link href={SIGN_IN_TO_BILLING} className={`${CTA} bg-primary text-primary-foreground hover:bg-primary/90`}>
      Upgrade to Pro
    </Link>
  ),
  academic: (
    <p className={`${CTA} border border-dashed border-border text-muted-foreground`}>
      Available soon
    </p>
  ),
  team: (
    <Link href={SIGN_IN_TO_BILLING} className={`${CTA} border border-border bg-background hover:bg-muted`}>
      Choose Team
    </Link>
  ),
  enterprise: (
    <a
      href={`mailto:${COMPANY.supportEmail}?subject=Enterprise%20plan`}
      className={`${CTA} border border-border bg-background hover:bg-muted`}
    >
      Contact us
    </a>
  ),
}

export default function PricingPage() {
  return (
    <div className="@container w-full max-w-7xl mx-auto px-6 pt-10 pb-20 text-foreground">
      <PublicNav />
      <h1 className="mt-8 text-3xl font-bold">Pricing</h1>
      <p className="mt-2 max-w-3xl text-muted-foreground">
        Every plan runs the same product: upload a dataset, get it summarised, engineer features
        and train, evaluate and deploy a model without writing code. The tiers differ only in how
        much of each you can do per {PERIOD}.
      </p>

      <div className="mt-8 grid gap-6 @2xl:grid-cols-2 @4xl:grid-cols-3 @6xl:grid-cols-5">
        {PLANS.map((plan) => (
          <TierCard key={plan.tier} plan={plan} />
        ))}
      </div>

      <section id="limits" className="mt-12 max-w-3xl space-y-3">
        <h2 className="text-xl font-semibold">What happens when you reach a limit</h2>
        <p className="text-muted-foreground">
          When you reach a limit, further requests of that kind are refused with an HTTP 402
          response until the limit resets. Nothing is queued, and nothing is billed as overage: you
          are never charged more than your plan&apos;s price. Limits reset on the first day of each{' '}
          {PERIOD} (UTC).
        </p>
        <p className="text-muted-foreground">
          The response says which limit was reached, how much of it was used, when it resets and
          whether a higher tier would lift it. An unlimited item has no ceiling on that plan; AI
          calls are capped on every plan, Enterprise included, because that is the ceiling on the
          model bill.
        </p>
      </section>

      <p className="mt-8 max-w-3xl text-sm text-muted-foreground">
        Subscriptions renew monthly or yearly, depending on the billing interval you choose, until
        cancelled, with a {COMPANY.refundWindowDays}-day
        money-back window on your first paid charge. See the{' '}
        <Link href="/legal/terms#refunds" className="text-primary hover:underline">
          refund policy
        </Link>{' '}
        and the{' '}
        <Link href="/legal/terms" className="text-primary hover:underline">
          Terms of Service
        </Link>
        .
      </p>
    </div>
  )
}
