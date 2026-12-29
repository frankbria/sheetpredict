/**
 * Public /help page (#1302).
 *
 * Every answer reads its facts from the source the code uses: `PLANS` for limits,
 * `COMPANY` for the refund window and addresses, `lib/trust/datasetFacts.ts` (held to
 * the backend by `test_trust_page_facts.py`) for upload types, sizes and what reaches
 * OpenAI. Where it is cheap, a test changes the source and sees the page change.
 */
import { render, screen, within } from '@testing-library/react'
import '@testing-library/jest-dom'
import HelpPage, { metadata } from '@/app/help/page'
import { ACCEPT } from '@/components/upload/UploadDropzone'
import { COMPANY } from '@/lib/legal/company'
import { PERIOD, planFor, storageLabel } from '@/lib/billing/plans'
import {
  AI_SAMPLE_ROWS,
  CHUNKED_UPLOAD_MB,
  MAX_UPLOAD_MB,
  PII_SCAN_SAMPLE_ROWS,
  SUMMARY_EXAMPLE_VALUES,
  UPLOAD_EXTENSIONS,
} from '@/lib/trust/datasetFacts'

function answer(name: RegExp): HTMLElement {
  return screen.getByRole('region', { name })
}

function textOf(name: RegExp): string {
  return answer(name).textContent ?? ''
}

describe('Help page', () => {
  it('has one h1, the shared public nav, and metadata with a canonical address', () => {
    render(<HelpPage />)
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('Help')
    expect(screen.getByRole('navigation', { name: /public/i })).toBeInTheDocument()
    expect(String(metadata.title)).toContain(COMPANY.serviceName)
    expect(metadata.alternates?.canonical).toBe('/help')
  })

  it('answers each of the questions the issue lists', () => {
    render(<HelpPage />)
    for (const question of [
      /what files can i upload/i,
      /plan limit/i,
      /how do i cancel/i,
      /refund/i,
      /delete my data or close my account/i,
      /sent to openai/i,
      /contact support/i,
    ]) {
      expect(answer(question)).toBeInTheDocument()
    }
  })

  describe('file types and sizes', () => {
    it('lists the types the upload routes read and the size cap', () => {
      render(<HelpPage />)
      const text = textOf(/what files can i upload/i)
      for (const extension of UPLOAD_EXTENSIONS) expect(text).toContain(extension)
      expect(text).toContain(`up to ${MAX_UPLOAD_MB} MB per file`)
      expect(text).toContain(`larger than ${CHUNKED_UPLOAD_MB} MB`)
    })

    it('names the same types the upload dropzone accepts', () => {
      expect(Object.values(ACCEPT).flat().sort()).toEqual([...UPLOAD_EXTENSIONS].sort())
    })
  })

  describe('plan limits', () => {
    it("states the Free plan's quotas and storage from PLANS", () => {
      render(<HelpPage />)
      const free = planFor('free')
      const text = textOf(/plan limit/i)
      expect(text).toContain(`${free.limits.training_runs} training runs`)
      expect(text).toContain(`${free.limits.predictions.toLocaleString('en-US')} predictions`)
      expect(text).toContain(`${free.limits.uploads} uploads`)
      expect(text).toContain(`${free.limits.ai_calls} AI calls`)
      expect(text).toContain(`per ${PERIOD}`)
      expect(text).toContain(`${storageLabel(free.storage_mb)} of storage`)
      expect(text).toMatch(/declined, never charged as an overage/)
      expect(within(answer(/plan limit/i)).getByRole('link', { name: 'Pricing' })).toHaveAttribute('href', '/pricing')
    })

    it('follows the plan source when a limit changes', () => {
      const free = planFor('free')
      const original = free.limits.uploads
      free.limits.uploads = 4321
      try {
        render(<HelpPage />)
        expect(textOf(/plan limit/i)).toContain('4,321 uploads')
      } finally {
        free.limits.uploads = original
      }
    })
  })

  it('says how to cancel and links the Terms section that says it in full', () => {
    render(<HelpPage />)
    const text = textOf(/how do i cancel/i)
    expect(text).toMatch(/Manage subscription/)
    expect(text).toMatch(/end of the period you have already paid for/)
    expect(within(answer(/how do i cancel/i)).getByRole('link', { name: /Terms/ })).toHaveAttribute(
      'href',
      '/legal/terms#refunds',
    )
  })

  it('states the refund window and address from COMPANY', () => {
    render(<HelpPage />)
    const region = answer(/refund/i)
    expect(region.textContent).toContain(`within ${COMPANY.refundWindowDays} days`)
    expect(within(region).getByRole('link', { name: COMPANY.supportEmail })).toHaveAttribute(
      'href',
      `mailto:${COMPANY.supportEmail}`,
    )
    expect(within(region).getByRole('link', { name: /refund policy/ })).toHaveAttribute('href', '/legal/terms#refunds')
  })

  it('names the self-service deletion and closure actions and the privacy address', () => {
    render(<HelpPage />)
    const region = answer(/delete my data or close my account/i)
    expect(region.textContent).toMatch(/Erase all my data, keep my account/)
    expect(region.textContent).toMatch(/Close my account/)
    expect(within(region).getByRole('link', { name: COMPANY.privacyEmail })).toBeInTheDocument()
    expect(within(region).getByRole('link', { name: /Privacy Policy/ })).toHaveAttribute(
      'href',
      '/legal/privacy#retention',
    )
  })

  it('states what reaches OpenAI with the figures the backend uses', () => {
    render(<HelpPage />)
    const region = answer(/sent to openai/i)
    const text = region.textContent ?? ''
    expect(text).toContain(`up to ${SUMMARY_EXAMPLE_VALUES} example values per column`)
    expect(text).toContain(`first ${PII_SCAN_SAMPLE_ROWS} values`)
    expect(text).toContain(`up to ${AI_SAMPLE_ROWS} sample rows`)
    expect(within(region).getByRole('link', { name: 'Security' })).toHaveAttribute('href', '/security#dataset')
    expect(within(region).getByRole('link', { name: /Privacy Policy/ })).toHaveAttribute(
      'href',
      '/legal/privacy#ai-features',
    )
  })

  it('gives the support address and makes no response-time promise', () => {
    render(<HelpPage />)
    const region = answer(/contact support/i)
    expect(within(region).getByRole('link', { name: COMPANY.supportEmail })).toHaveAttribute(
      'href',
      `mailto:${COMPANY.supportEmail}`,
    )
    expect(region.textContent).not.toMatch(/\b(hours?|business days?|within \d+)\b/i)
  })
})
