import { apiRequest } from './common'

export type VoiceDraft = {
  attempt_id: string
  turn_id: string
  status: 'capturing' | 'finalizing' | 'ready' | 'interrupted' | 'cancelled' | 'expired'
  segments: { segment_id: string; text: string }[]
  transcript: string
  error_code: string | null
  is_current: boolean
  expires_at: string
  created_at: string
}

export const voiceApi = {
  list: (sessionId: string, turnId: string) => apiRequest<{ items: VoiceDraft[] }>(
    `/interviews/${sessionId}/voice-drafts?turn_id=${encodeURIComponent(turnId)}`, undefined, 10_000,
  ),
  get: (sessionId: string, attemptId: string) => apiRequest<VoiceDraft>(
    `/interviews/${sessionId}/voice-drafts/${attemptId}`, undefined, 10_000,
  ),
  discard: (sessionId: string, turnId: string, attemptId: string) => apiRequest<void>(
    `/interviews/${sessionId}/voice-drafts/${attemptId}?turn_id=${encodeURIComponent(turnId)}`, { method: 'DELETE' }, 10_000,
  ),
}
