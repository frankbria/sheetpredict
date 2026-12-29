import { COMPANY } from '@/lib/legal/company'

/**
 * The support and privacy addresses from `COMPANY`. No response time is stated: the
 * owner has not set one. When they do, it is one more sentence in the first paragraph.
 */
export function ContactAnswer() {
  return (
    <section aria-labelledby="contact-heading" id="contact">
      <h2 id="contact-heading">How do I contact support?</h2>
      <p>
        Email <a href={`mailto:${COMPANY.supportEmail}`}>{COMPANY.supportEmail}</a> about billing,
        refunds, your account or anything in the product.
      </p>
      <p>
        For questions about your personal data or to exercise your privacy rights, email{' '}
        <a href={`mailto:${COMPANY.privacyEmail}`}>{COMPANY.privacyEmail}</a>.
      </p>
    </section>
  )
}
