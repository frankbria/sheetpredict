/**
 * "Close my account" (#1298): its own confirmation, honest copy about what is kept,
 * and a sign-out only after a clean closure, once the summary has been read.
 */
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { signOut } from 'next-auth/react';
import { CloseAccountSection } from '@/components/settings/CloseAccountSection';
import { erasureApi } from '@/lib/services/erasure';
import type { EraseResponse } from '@/lib/types/erasure';

jest.mock('next-auth/react', () => ({ signOut: jest.fn() }));
jest.mock('@/lib/services/erasure', () => ({
  erasureApi: { closeAccount: jest.fn() },
}));

function response(failures: string[] = []): EraseResponse {
  const status = failures.length ? 'completed_with_residuals' : 'completed';
  return {
    erasure_id: 'e1',
    status,
    manifest: {
      target_type: 'user',
      target_id: 'u1',
      subject_user_id: 'u1',
      erasure_id: 'e1',
      documents_deleted: { nextauth_users: 1 },
      s3_objects_deleted: [],
      redis_keys_evicted: 0,
      failures,
      notes: [],
      idempotent_noop: false,
      completed_at: '2026-12-29T00:00:00Z',
      total_documents_deleted: 1,
      status,
    },
  };
}

function confirm() {
  fireEvent.click(screen.getByTestId('close-account'));
  fireEvent.change(screen.getByLabelText(/type/i), { target: { value: 'CLOSE' } });
  fireEvent.click(screen.getByTestId('confirm-erasure'));
}

describe('CloseAccountSection', () => {
  beforeEach(() => jest.clearAllMocks());

  it('says billing stops and what is kept before anything happens', () => {
    render(<CloseAccountSection />);
    fireEvent.click(screen.getByTestId('close-account'));

    expect(screen.getByText(/your subscription is cancelled now/i)).toBeInTheDocument();
    expect(screen.getByText(/record of your subscription and its invoices/i)).toBeInTheDocument();
    expect(screen.getByTestId('confirm-erasure')).toBeDisabled();
  });

  it('signs out only when the summary of a clean closure is closed', async () => {
    (erasureApi.closeAccount as jest.Mock).mockResolvedValue(response());
    render(<CloseAccountSection />);

    confirm();

    await waitFor(() => expect(screen.getByText(/Done\. Removed 1 record/i)).toBeInTheDocument());
    expect(signOut).not.toHaveBeenCalled();
    fireEvent.click(screen.getByTestId('erasure-close'));
    expect(signOut).toHaveBeenCalledWith({ redirectTo: '/' });
  });

  it('keeps the person signed in when the closure left residuals', async () => {
    (erasureApi.closeAccount as jest.Mock).mockResolvedValue(response(['s3 delete: timed out']));
    render(<CloseAccountSection />);

    confirm();

    await waitFor(() => expect(screen.getByRole('alert')).toHaveTextContent(/retry/i));
    fireEvent.click(screen.getByText('Cancel'));
    expect(signOut).not.toHaveBeenCalled();
  });

  it('shows the reason when Stripe would not cancel', async () => {
    (erasureApi.closeAccount as jest.Mock).mockRejectedValue(
      new Error('Your subscription could not be cancelled just now, so nothing was changed.'),
    );
    render(<CloseAccountSection />);

    confirm();

    await waitFor(() => expect(screen.getByRole('alert')).toHaveTextContent(/nothing was changed/i));
    expect(signOut).not.toHaveBeenCalled();
  });
});
