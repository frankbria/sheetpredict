/**
 * Deploying and undeploying a model on the real MLModel surface (#84).
 *
 * A deployed model is a live prediction endpoint, and each plan allows a number of
 * them at once (`live_models` in `plans.json`, enforced by
 * `app/billing/live_models.py`). Deploying past the limit is a `quota_exceeded`
 * 402, which `apiError` turns into the plan-limit dialog; undeploying frees a place.
 */
import { API_URL } from '@/lib/constants'
import { getAuthToken } from '@/lib/auth-helpers'
import { apiError } from '@/lib/services/apiError'
import type { DeployResponse } from '@/lib/types/api'

async function deploymentRequest(modelId: string, init: RequestInit): Promise<Response> {
  const token = await getAuthToken()
  return fetch(`${API_URL}/ml/${modelId}/deploy`, {
    ...init,
    headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
  })
}

/**
 * `PUT /ml/{id}/deploy`. The endpoint is passed so the URL shown matches the host
 * the browser talks to.
 */
export async function deployModel(modelId: string, endpoint: string): Promise<DeployResponse> {
  const response = await deploymentRequest(modelId, { method: 'PUT', body: JSON.stringify({ endpoint }) })
  if (!response.ok) throw await apiError(response, 'Failed to deploy the model')
  return (await response.json()) as DeployResponse
}

/** `DELETE /ml/{id}/deploy`: the model and its API keys are kept. */
export async function undeployModel(modelId: string): Promise<void> {
  const response = await deploymentRequest(modelId, { method: 'DELETE' })
  if (!response.ok) throw await apiError(response, 'Failed to undeploy the model')
}
