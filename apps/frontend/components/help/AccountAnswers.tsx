import Link from 'next/link'
import { PERIOD } from '@/lib/billing/plans'
import { COMPANY } from '@/lib/legal/company'
import { freePlanQuotas, freePlanStorage } from './helpFacts'

/** Terms section 5 (declined, never an overage) and what `PlanLimitDialog` shows. */
export function PlanLimitAnswer() {
  return (
    <section aria-labelledby="limits-heading" id="limits">
      <h2 id="limits-heading">What happens when I reach a plan limit?</h2>
      <p>
        Each plan allows a number of training runs, predictions, uploads and AI calls per {PERIOD},
        and a storage cap. On the Free plan that is {freePlanQuotas()}{' '}per {PERIOD}, with{' '}
        {freePlanStorage()}{' '}of storage.
      </p>
      <p>
        A request that would go over a limit is declined, never charged as an overage. The app tells
        you which limit you reached, how much of it you have used and when it resets, and offers a
        larger plan where there is one. Every plan&apos;s limits are on{' '}
        <Link href="/pricing">Pricing</Link>.
      </p>
    </section>
  )
}

/** Terms section 6: cancel in the billing portal, effective at the end of the paid period. */
export function CancelAnswer() {
  return (
    <section aria-labelledby="cancel-heading" id="cancel">
      <h2 id="cancel-heading">How do I cancel?</h2>
      <p>
        Go to Settings, then Billing, and choose Manage subscription. It opens our payment
        processor&apos;s customer portal, where you can cancel at any time. Cancelling takes effect at
        the end of the period you have already paid for, and you keep access until then. See the{' '}
        <Link href="/legal/terms#refunds">Terms, section 6</Link>.
      </p>
    </section>
  )
}

/** `COMPANY.refundWindowDays`, the window the Terms and /security state. */
export function RefundAnswer() {
  return (
    <section aria-labelledby="refund-heading" id="refund">
      <h2 id="refund-heading">Can I get a refund?</h2>
      <p>
        Yes, on your first paid charge: email{' '}
        <a href={`mailto:${COMPANY.supportEmail}`}>{COMPANY.supportEmail}</a> within{' '}
        {COMPANY.refundWindowDays}{' '}days of it and we will refund it in full. After that,
        cancelling stops future charges, but the current period is not prorated or refunded. The{' '}
        <Link href="/legal/terms#refunds">refund policy</Link> has the full wording.
      </p>
    </section>
  )
}

/** The erasure actions in Settings and on the dashboard, and the Privacy Policy's section 6. */
export function DeleteAnswer() {
  return (
    <section aria-labelledby="delete-heading" id="delete">
      <h2 id="delete-heading">How do I delete my data or close my account?</h2>
      <ul>
        <li>
          <strong>One dataset:</strong> delete it from the dashboard. That removes the uploaded file
          and its stored versions, the analysis records tied to it, and the models trained on it.
        </li>
        <li>
          <strong>All your data, keeping the account:</strong> Settings, then Erase all my data,
          keep my account.
        </li>
        <li>
          <strong>Closing the account:</strong> Settings, then Close my account. It cancels your
          subscription, erases your data and deletes your sign-in record. Signing in again later
          starts a new, empty account. Invoices are kept for as long as the law requires.
        </li>
        <li>
          <strong>Anything else:</strong> email{' '}
          <a href={`mailto:${COMPANY.privacyEmail}`}>{COMPANY.privacyEmail}</a> and we will erase
          records the self-service actions do not reach.
        </li>
      </ul>
      <p>
        What is kept afterwards is listed in{' '}
        <Link href="/legal/privacy#retention">section 6 of the Privacy Policy</Link>.
      </p>
    </section>
  )
}
