import Link from 'next/link'
import {
  AI_SAMPLE_ROWS,
  CHUNKED_UPLOAD_MB,
  MAX_UPLOAD_MB,
  PII_SCAN_SAMPLE_ROWS,
  SUMMARY_EXAMPLE_VALUES,
} from '@/lib/trust/datasetFacts'
import { COMPANY } from '@/lib/legal/company'
import { uploadTypes } from './helpFacts'

/** Types from `_READERS` and the size cap from `MAX_UPLOAD_BYTES`, both via `datasetFacts.ts`. */
export function UploadsAnswer() {
  return (
    <section aria-labelledby="files-heading" id="files">
      <h2 id="files-heading">What files can I upload?</h2>
      <p>
        A spreadsheet saved as {uploadTypes()}{' '}(CSV or Excel), up to {MAX_UPLOAD_MB} MB per file.
        Files larger than {CHUNKED_UPLOAD_MB} MB are uploaded in chunks. Other formats, database
        connections and joining several files are not supported. Each upload also counts against
        your plan&apos;s storage; see <Link href="/pricing">Pricing</Link>.
      </p>
    </section>
  )
}

/** What reaches OpenAI, as /security and the Privacy Policy's section 5 state it. */
export function OpenAIAnswer() {
  return (
    <section aria-labelledby="openai-heading" id="openai">
      <h2 id="openai-heading">What is sent to OpenAI?</h2>
      <p>
        After an upload, the AI summary sends OpenAI the file name, the row and column counts, each
        column&apos;s name, type and counts of unique and missing values, and up to{' '}
        {SUMMARY_EXAMPLE_VALUES}{' '}example values per column. Uploads are scanned for personal
        data (the first {PII_SCAN_SAMPLE_ROWS}{' '}values of each column), and the example values of
        a flagged column are replaced with placeholders before they are sent. The AI Insights panel
        on the Explore page sends up to {AI_SAMPLE_ROWS}{' '}sample rows of the dataset.
      </p>
      <p>
        If you do not want dataset content sent to OpenAI, email{' '}
        <a href={`mailto:${COMPANY.privacyEmail}`}>{COMPANY.privacyEmail}</a> and we will turn the
        AI features off for your account. The details are on the{' '}
        <Link href="/security#dataset">Security</Link> page and in{' '}
        <Link href="/legal/privacy#ai-features">section 5 of the Privacy Policy</Link>.
      </p>
    </section>
  )
}
