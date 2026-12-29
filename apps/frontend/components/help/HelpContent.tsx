import { PublicNav } from '@/components/PublicNav'
import { CancelAnswer, DeleteAnswer, PlanLimitAnswer, RefundAnswer } from './AccountAnswers'
import { ContactAnswer } from './ContactAnswer'
import { OpenAIAnswer, UploadsAnswer } from './DataAnswers'

/** The public /help page (#1302): each answer reads its facts from the source the code uses. */
export function HelpContent() {
  return (
    <div className="mx-auto w-full max-w-3xl px-6 pb-24 pt-6 text-foreground">
      <PublicNav />
      <article className="prose prose-slate mt-8 max-w-none dark:prose-invert prose-headings:scroll-mt-6">
        <h1>Help</h1>
        <p className="lead">The questions people ask first, and where the full answer lives.</p>
        <UploadsAnswer />
        <PlanLimitAnswer />
        <CancelAnswer />
        <RefundAnswer />
        <DeleteAnswer />
        <OpenAIAnswer />
        <ContactAnswer />
      </article>
    </div>
  )
}
