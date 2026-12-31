/**
 * Auth error page: the "opening soon" message (issues #261, #770).
 *
 * A sign-in the invite list refuses redirects to /auth/error?error=AccessDenied; the
 * page must say plainly that sign-up opens soon and offer to tell them when, not show
 * an error or a bare refusal.
 */

import { render, screen } from '@testing-library/react';
import AuthErrorPage from '@/app/auth/error/page';
import { COMPANY } from '@/lib/legal/company';

let mockError: string | null = 'AccessDenied';

jest.mock('next/navigation', () => ({
  useSearchParams: () => ({ get: () => mockError }),
}));

describe('AuthErrorPage', () => {
  // A visitor who isn't on the invite list arrived early: they see a plain
  // "opening soon" message and a way to hear when sign-up opens, never a refusal.
  it('tells a visitor who is not invited that sign-up is opening soon', () => {
    mockError = 'AccessDenied';
    render(<AuthErrorPage />);
    expect(screen.getByText('Opening soon')).toBeInTheDocument();
    expect(screen.getByText(/isn't open for new accounts yet/i)).toBeInTheDocument();
    expect(screen.getByText(/open to everyone soon/i)).toBeInTheDocument();
    expect(screen.queryByText(/invite required|denied|error/i)).not.toBeInTheDocument();
    // asChild renders the action as a real <a> (role "link"), not a nested <button>.
    expect(screen.getByRole('link', { name: /get notified when we open/i })).toBeInTheDocument();
  });

  it('asks the company support mailbox to tell them when it opens, by default (#770)', () => {
    mockError = 'AccessDenied';
    render(<AuthErrorPage />);
    expect(screen.getByRole('link', { name: /get notified/i }).getAttribute('href')).toBe(
      `mailto:${COMPANY.supportEmail}?subject=Tell%20me%20when%20${COMPANY.serviceName}%20opens`,
    );
  });

  it.each(['__proto__', 'toString', 'constructor'])(
    'shows the default message for the inherited key %s instead of crashing',
    (key) => {
      mockError = key;
      render(<AuthErrorPage />);
      expect(screen.getByText('An unexpected error occurred.')).toBeInTheDocument();
    },
  );

  // #1300: accounts are never linked by email, so the same address from a second
  // provider is refused; the person is told how to get in, not shown an error code.
  it('tells someone whose email already has an account to sign in the way they did before', () => {
    mockError = 'OAuthAccountNotLinked';
    render(<AuthErrorPage />);
    expect(
      screen.getByText(
        'This email already has a SheetPredict account. Sign in the way you did before (for example, with Google).',
      ),
    ).toBeInTheDocument();
  });

  it('offers no notify action for unrelated errors', () => {
    mockError = 'Configuration';
    render(<AuthErrorPage />);
    expect(screen.getByText('Authentication Error')).toBeInTheDocument();
    expect(
      screen.queryByRole('link', { name: /get notified/i }),
    ).not.toBeInTheDocument();
  });
});
