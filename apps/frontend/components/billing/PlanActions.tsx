'use client'

/**
 * What the billing page offers under the plan card: the upgrade choices on the
 * free tier, the Stripe portal on a paid one, and a note when paid plans are
 * off on this deployment. Enterprise is sales-led (#474 AC3): a contact line,
 * never a checkout button.
 */
import Link from 'next/link'
import { useState, type ReactNode } from 'react'
import { Button } from '@/components/ui/button'
import { Alert, AlertDescription } from '@/components/ui/alert'
import { COMPANY } from '@/lib/legal/company'
import { annualPriceLabel, planFor, priceLabel, type BillingInterval, type PlanTier } from '@/lib/billing/plans'
import { BillingService, type BillingStatus } from '@/lib/services/billing'

type Start = () => Promise<{ url: string }>

interface Choice {
  key: string
  tier: PlanTier
  interval: BillingInterval
  label: string
  variant: 'default' | 'outline'
}

/**
 * The self-serve choices for a free user. The price is on the button that starts
 * the charge (#475 AC3), from the same source the public pricing page renders.
 */
export const UPGRADE_CHOICES: readonly Choice[] = [
  { key: 'pro-month', tier: 'pro', interval: 'month', label: `Upgrade to Pro · ${priceLabel(planFor('pro'))}`, variant: 'default' },
  { key: 'pro-year', tier: 'pro', interval: 'year', label: `Pro, billed yearly · ${annualPriceLabel(planFor('pro'))}`, variant: 'outline' },
  { key: 'team-month', tier: 'team', interval: 'month', label: `Choose ${planFor('team').name} · ${priceLabel(planFor('team'))}`, variant: 'outline' },
]

const buttonLabel = (choice: Choice, chosen: string | null, redirecting: boolean): string =>
  redirecting && chosen === choice.key ? 'Redirecting…' : choice.label

function UpgradeOptions({ redirecting, go }: { redirecting: boolean; go: (start: Start) => void }) {
  const [chosen, setChosen] = useState<string | null>(null)
  const academic = planFor('academic')
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap gap-2">
        {UPGRADE_CHOICES.map((choice) => (
          <Button
            key={choice.key}
            variant={choice.variant}
            disabled={redirecting}
            onClick={() => {
              setChosen(choice.key)
              go(() => BillingService.startCheckout(choice.tier, choice.interval))
            }}
          >
            {buttonLabel(choice, chosen, redirecting)}
          </Button>
        ))}
      </div>
      {/* Academic verification (university sign-in) is not built yet, and the
          backend refuses its checkout (403): a label, never a button. */}
      <p className="text-sm text-muted-foreground" data-testid="academic-soon">
        {`${academic.name} · ${priceLabel(academic)}: Available soon. ${academic.note}`}
      </p>
      {/* The terms the charge is made under, at the point of the charge (#473). */}
      <p className="text-xs text-muted-foreground">
        <Link href="/pricing" className="text-primary hover:underline">
          Compare plans
        </Link>
        . Subscriptions renew monthly or yearly, depending on the billing interval you choose,
        until cancelled. By upgrading you agree to our{' '}
        <Link href="/legal/terms" className="text-primary hover:underline">
          Terms of Service
        </Link>{' '}
        and{' '}
        <Link href="/legal/terms#refunds" className="text-primary hover:underline">
          refund policy
        </Link>
        .
      </p>
    </div>
  )
}

const manageLabel = (redirecting: boolean): string => (redirecting ? 'Redirecting…' : 'Manage subscription')

function ManageSubscription({ redirecting, go }: { redirecting: boolean; go: (start: Start) => void }) {
  return (
    <Button variant="outline" disabled={redirecting} onClick={() => go(() => BillingService.openPortal())}>
      {manageLabel(redirecting)}
    </Button>
  )
}

function PaidPlansOff() {
  // Not an error state. The free invite-only beta runs exactly like this, and
  // saying so is better than showing a button that cannot work.
  return (
    <Alert>
      <AlertDescription>
        Paid plans are not enabled on this deployment. You are on the Free tier with the limits shown
        above.
      </AlertDescription>
    </Alert>
  )
}

function EnterpriseContact() {
  return (
    <p className="text-sm text-muted-foreground">
      Need unlimited training, predictions and uploads?{' '}
      <a href={`mailto:${COMPANY.supportEmail}?subject=Enterprise%20plan`} className="text-primary hover:underline">
        Contact us
      </a>{' '}
      about Enterprise.
    </p>
  )
}

type ActionKind = 'off' | 'upgrade' | 'manage'

/** Which offer a status gets: nothing to buy, the upgrade choices, or the portal. */
export function actionKind(status: Pick<BillingStatus, 'configured' | 'tier'>): ActionKind {
  if (!status.configured) return 'off'
  return status.tier === 'free' ? 'upgrade' : 'manage'
}

/** Whether to point at sales: billing is on and the user is not already on Enterprise. */
export const offersEnterprise = (status: Pick<BillingStatus, 'configured' | 'tier'>): boolean =>
  status.configured && status.tier !== 'enterprise'

export function PlanActions({
  status,
  redirecting,
  go,
}: {
  status: BillingStatus
  redirecting: boolean
  go: (start: Start) => void
}) {
  const actions: Record<ActionKind, ReactNode> = {
    off: <PaidPlansOff />,
    upgrade: <UpgradeOptions redirecting={redirecting} go={go} />,
    manage: <ManageSubscription redirecting={redirecting} go={go} />,
  }
  const enterprise = { true: <EnterpriseContact />, false: null }
  return (
    <>
      {actions[actionKind(status)]}
      {enterprise[`${offersEnterprise(status)}`]}
    </>
  )
}
