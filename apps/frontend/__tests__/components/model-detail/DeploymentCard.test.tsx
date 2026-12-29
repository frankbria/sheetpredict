/**
 * The model page's deployment card: a tenant at the live-model limit is told to
 * undeploy a model, and this is where they can, for any of their models.
 */
import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import '@testing-library/jest-dom'
import { DeploymentCard } from '@/components/model-detail/DeploymentCard'

jest.mock('@/lib/auth-helpers', () => ({ getAuthToken: jest.fn().mockResolvedValue('token') }))
jest.mock('@/lib/constants', () => ({ API_URL: 'http://localhost:8000/api/v1' }))

const mockFetch = jest.fn()

beforeEach(() => {
  mockFetch.mockReset()
  global.fetch = mockFetch
})

describe('DeploymentCard', () => {
  it('undeploys a deployed model with DELETE /ml/{id}/deploy', async () => {
    mockFetch.mockResolvedValueOnce({ ok: true, json: () => Promise.resolve({ status: 'undeployed' }) })
    render(<DeploymentCard modelId="m-1" isDeployed />)

    fireEvent.click(screen.getByRole('button', { name: /undeploy model/i }))

    expect(await screen.findByText(/^Not deployed\./)).toBeInTheDocument()
    expect(mockFetch).toHaveBeenCalledWith(
      'http://localhost:8000/api/v1/ml/m-1/deploy',
      expect.objectContaining({ method: 'DELETE' }),
    )
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })

  it('stays deployed and says so when the undeploy fails', async () => {
    mockFetch.mockResolvedValueOnce({ ok: false, status: 500, json: () => Promise.resolve({}) })
    render(<DeploymentCard modelId="m-1" isDeployed />)

    fireEvent.click(screen.getByRole('button', { name: /undeploy model/i }))

    expect(await screen.findByRole('alert')).toHaveTextContent('could not be undeployed')
    await waitFor(() => expect(screen.getByRole('button', { name: /undeploy model/i })).toBeEnabled())
  })

  it('offers no undeploy for a model that is not deployed, and links Pricing', () => {
    render(<DeploymentCard modelId="m-2" isDeployed={false} />)
    expect(screen.queryByRole('button', { name: /undeploy/i })).not.toBeInTheDocument()
    expect(screen.getByText(/Not deployed/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Pricing' })).toHaveAttribute('href', '/pricing')
  })
})
