import { PostalAddress } from '@/components/legal/PostalAddress'
import { COMPANY } from '@/lib/legal/company'

/**
 * The support and privacy addresses from `COMPANY`, and the reply time the owner set
 * for support, in their wording.
 */
export function ContactAnswer() {
  return (
    <section aria-labelledby="contact-heading" id="contact">
      <h2 id="contact-heading">How do I contact support?</h2>
      <p>
        Email <a href={`mailto:${COMPANY.supportEmail}`}>{COMPANY.supportEmail}</a> about billing,
        refunds, your account or anything in the product. We reply within two business days.
      </p>
      <p>
        For questions about your personal data or to exercise your privacy rights, email{' '}
        <a href={`mailto:${COMPANY.privacyEmail}`}>{COMPANY.privacyEmail}</a>.
      </p>
      <p>By post:</p>
      <PostalAddress />
    </section>
  )
}
