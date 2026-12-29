import { AI_UNAVAILABLE, chatFailureMessage } from '@/components/chat/chatFailureMessage'
import { ApiError, QuotaExceededError } from '@/lib/services/apiError'

describe('chatFailureMessage', () => {
  it('keeps the backend sentence for a plan limit', () => {
    const quota = new QuotaExceededError({ error: 'quota_exceeded', metric: 'ai_calls', message: 'You have used all 30 AI calls.' }, 'fallback')
    expect(chatFailureMessage(quota)).toBe(quota.message)
  })

  it('says AI is temporarily unavailable for a 503', () => {
    expect(chatFailureMessage(new ApiError(503, 'AI service unavailable', 'AI service unavailable'))).toBe(AI_UNAVAILABLE)
  })

  it('names a network failure', () => {
    expect(chatFailureMessage(new TypeError('Failed to fetch'))).toMatch(/network error/)
  })

  it('falls back to a generic apology for anything else', () => {
    expect(chatFailureMessage(new ApiError(500, 'x', 'Internal server error'))).toMatch(/^I apologize, but I encountered an error/)
    expect(chatFailureMessage('weird')).toMatch(/^I apologize/)
  })
})
