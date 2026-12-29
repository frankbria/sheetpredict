import { ApiError, QuotaExceededError } from '@/lib/services/apiError'

const GENERIC = 'I apologize, but I encountered an error processing your request.'

/** What the chat says for a 503: the AI is off (open breaker, daily ceiling or the
 *  OpenAI spending cap). Nothing the user did, and nothing they can fix by retrying now. */
export const AI_UNAVAILABLE = 'AI analysis is temporarily unavailable. Please try again later.'

const NETWORK = 'I apologize, but there was a network error. Please check your internet connection and try again.'

/** The assistant line shown when a chat request fails. A plan-limit error keeps the
 *  backend's own sentence (the dialog has opened too). */
export function chatFailureMessage(error: unknown): string {
  if (error instanceof QuotaExceededError) return error.message
  if (error instanceof ApiError && error.status === 503) return AI_UNAVAILABLE
  if (error instanceof Error && /network|fetch/.test(error.message)) return NETWORK
  return GENERIC
}
