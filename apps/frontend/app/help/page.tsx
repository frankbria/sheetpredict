import type { Metadata } from 'next'
import { HelpContent } from '@/components/help/HelpContent'
import { COMPANY } from '@/lib/legal/company'

export const metadata: Metadata = {
  title: `Help | ${COMPANY.serviceName}`,
  description: `Answers to the first questions about ${COMPANY.serviceName}: file types and sizes, plan limits, cancelling, refunds, deleting your data, what is sent to OpenAI, and how to contact support.`,
  alternates: { canonical: '/help' },
}

/** Public (an exact-path exemption in middleware.ts, #1302). */
export default function HelpPage() {
  return <HelpContent />
}
