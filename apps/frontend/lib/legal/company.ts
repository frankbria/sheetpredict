/**
 * Single source of truth for the identity and disclosure facts the legal pages
 * publish (issue #473).
 *
 * These are founder decisions, not implementation details — the entity, the
 * governing law and the refund window were chosen deliberately. Change them
 * here and both pages follow; the page tests read the same constants, so a
 * change that contradicts a stated fact fails rather than silently shipping.
 *
 * The sub-processor list is a legal claim about where customer data actually
 * goes, so each entry is traceable to code:
 *   AWS S3          app/services/s3_service.py
 *   MongoDB Atlas   app/main.py (Beanie/Motor)
 *   OpenAI          app/services/dataset_summarization.py (5 sample rows)
 *   Stripe          app/api/routes/billing.py
 *   Google/GitHub   apps/frontend/auth.ts
 *   Sentry          lib/observability/sentry.ts, app/observability.py
 *   Resend          app/services/email_service.py (job notifications, #494)
 *   Hostinger       docker-compose.deploy.yml (the server every container runs on)
 * Redis is deliberately absent: it runs in a container on that server, so it
 * is a hosting component rather than a third party receiving customer data.
 * The host's row names the company only, never a hostname or an address.
 */

export const COMPANY = {
  /** Product name as it appears to users. */
  serviceName: 'SheetPredict',
  /** The one-line value proposition, word for word from docs/product/positioning.md. */
  valueLine:
    'SheetPredict turns a spreadsheet into a validated, explained, deployable model in minutes — and shows its work.',
  /** The PII proof point, word for word from docs/product/positioning.md section 4: the in-app upload routes scan for PII (#1110). */
  piiProof:
    'PII is scanned when you upload in the app',
  /**
   * The contracting party. The site, the emails and the Stripe account all name
   * this one business (#1297): a customer who sees another name on the receipt or
   * the card statement is more likely to dispute the charge.
   */
  legalEntity: 'Noatak Enterprises, LLC, dba SheetPredict',
  governingLaw: 'State of Arizona, USA',
  privacyEmail: 'privacy@sheetpredict.app',
  supportEmail: 'support@sheetpredict.app',
  /**
   * The business's postal address, one line each, as the legal and help pages show it.
   * Every email the backend sends ends with the same lines
   * (`app/services/email_service.py::POSTAL_ADDRESS`, CAN-SPAM); a test keeps the two equal.
   */
  postalAddress: [
    'Noatak Enterprises, LLC',
    '2501 W Happy Valley Rd Suite 4',
    '#1054',
    'Phoenix, AZ 85085',
    'United States',
  ],
  /** Money-back window on a customer's first paid charge, in days. */
  refundWindowDays: 14,
  /**
   * Longest a deleted record can survive in backups: Atlas keeps weekly
   * snapshots for 4 weeks and S3 purges noncurrent versions at 30 days
   * (docs/ops/DATA_ERASURE_AND_BACKUP_RUNBOOK.md), so 35 days is the
   * honest ceiling rather than a round number.
   */
  backupHorizonDays: 35,
  /** Last changed for the business's postal address; before that, the operator's name and contact addresses (#1297) and account closure (#1298). */
  effectiveDate: 'January 2, 2027',
  /** Last changed, with the Terms, for the business's postal address; before that, the operator's name and addresses (#1297) and account closure (#1298). */
  privacyEffectiveDate: 'January 2, 2027',
} as const

export interface SubProcessor {
  name: string
  purpose: string
  privacyUrl: string
}

export const SUB_PROCESSORS: readonly SubProcessor[] = [
  {
    name: 'AWS S3',
    purpose: 'Stores your uploaded dataset files and trained model artifacts.',
    privacyUrl: 'https://aws.amazon.com/privacy/',
  },
  {
    name: 'Hostinger (Hostinger Operations UAB)',
    purpose:
      'Runs the servers in the United States that run the application. Your requests and uploaded files pass through them and training and prediction jobs run on them; files are stored in AWS S3 and records in MongoDB Atlas.',
    privacyUrl: 'https://www.hostinger.com/legal/privacy-policy',
  },
  {
    name: 'MongoDB Atlas',
    purpose: 'Stores your account record, dataset metadata, and job history.',
    privacyUrl: 'https://www.mongodb.com/legal/privacy-policy',
  },
  {
    name: 'OpenAI',
    purpose:
      'Generates dataset summaries, feature suggestions and result explanations. Receives your column names and up to five sample rows of the dataset being analysed.',
    privacyUrl: 'https://openai.com/policies/privacy-policy',
  },
  {
    name: 'Stripe',
    purpose: 'Processes subscription payments and holds your billing details.',
    privacyUrl: 'https://stripe.com/privacy',
  },
  {
    name: 'Resend',
    purpose:
      'Delivers the email we send when one of your training or batch prediction jobs finishes or fails. Receives your email address and the message: the name and id of the job, for a failure the reason, and a link to turn these emails off, which carries your account id. No dataset content.',
    privacyUrl: 'https://resend.com/legal/privacy-policy',
  },
  {
    name: 'Sentry',
    purpose:
      'Receives error reports when something breaks: the stack trace, the page address without its query string (the address itself can include a dataset or model id), and browser details. No account identity is attached, and the app sends no dataset content on purpose; an error message is sent as it was raised.',
    privacyUrl: 'https://sentry.io/privacy/',
  },
  {
    name: 'Plausible Analytics',
    purpose:
      'Counts visits to our public pages while you are signed out. Receives the address of the page with only its campaign tags (utm_source, utm_medium, utm_campaign, utm_content, utm_term, ref) kept from the query string, as the link you followed wrote them except any value with an @ in it, the name of the outside site that led you to ours, with your IP address and browser details, which it uses to count a visitor for one day and does not store. It sets no cookie. Nothing inside the app is sent, and we attach no account identity and no dataset content.',
    privacyUrl: 'https://plausible.io/privacy',
  },
  {
    name: 'Google',
    purpose: 'Authenticates you if you sign in with Google. Receives no dataset content.',
    privacyUrl: 'https://policies.google.com/privacy',
  },
  {
    name: 'GitHub',
    purpose: 'Authenticates you if you sign in with GitHub. Receives no dataset content.',
    privacyUrl: 'https://docs.github.com/en/site-policy/privacy-policies',
  },
]
