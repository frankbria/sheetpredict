import { COMPANY } from '@/lib/legal/company'

/** The business's postal address from `COMPANY`, one line each. */
export function PostalAddress() {
  return (
    <address className="not-italic">
      {COMPANY.postalAddress.map((line) => (
        <span key={line} className="block">
          {line}
        </span>
      ))}
    </address>
  )
}
