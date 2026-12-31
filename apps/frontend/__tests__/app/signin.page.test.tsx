import { render, screen, fireEvent } from '@testing-library/react';
import { signIn } from 'next-auth/react';
import SignInPage from '@/app/auth/signin/page';

// Local mocks override the global jest.setup defaults so we can drive the
// callbackUrl and observe the post-auth redirect.
const push = jest.fn();
let search = new URLSearchParams();
let sessionStatus: 'authenticated' | 'unauthenticated' = 'authenticated';

jest.mock('next/navigation', () => ({
  useRouter: () => ({ push }),
  useSearchParams: () => search,
}));

jest.mock('next-auth/react', () => ({
  signIn: jest.fn(),
  useSession: () => ({ status: sessionStatus }),
}));

const mockSignIn = signIn as jest.MockedFunction<typeof signIn>;

describe('SignInPage open-redirect guard (issue #271)', () => {
  beforeEach(() => {
    push.mockReset();
    mockSignIn.mockReset();
    sessionStatus = 'authenticated';
  });

  it('redirects an off-site callbackUrl to the safe /upload default', () => {
    search = new URLSearchParams({ callbackUrl: 'https://evil.example' });
    render(<SignInPage />);
    expect(push).toHaveBeenCalledWith('/upload');
    expect(push).not.toHaveBeenCalledWith('https://evil.example');
  });

  it('preserves a legitimate relative callbackUrl', () => {
    search = new URLSearchParams({ callbackUrl: '/explore/abc' });
    render(<SignInPage />);
    expect(push).toHaveBeenCalledWith('/explore/abc');
  });

  // All sign-in buttons (Google/GitHub, and the dev-only credentials form) read
  // the same sanitized `callbackUrl` variable, so proving one OAuth path proves
  // them all — the credentials path is identical code, gated to development.
  it('passes the sanitized URL (not the off-site one) to signIn on the OAuth path', () => {
    sessionStatus = 'unauthenticated';
    search = new URLSearchParams({ callbackUrl: 'https://evil.example' });
    render(<SignInPage />);
    fireEvent.click(screen.getByRole('button', { name: /Continue with Google/i }));
    expect(mockSignIn).toHaveBeenCalledWith('google', { callbackUrl: '/upload' });
    expect(mockSignIn).not.toHaveBeenCalledWith(
      'google',
      expect.objectContaining({ callbackUrl: 'https://evil.example' }),
    );
  });
});

// the sign-up page is no longer where NextAuth drops a first sign-in, so the
// sign-in page links it (the route-reachability guard needs a link too).
describe('SignInPage sign-up link', () => {
  beforeEach(() => {
    sessionStatus = 'unauthenticated';
    search = new URLSearchParams();
  });

  it('links the create-account page', () => {
    render(<SignInPage />);
    expect(screen.getByRole('link', { name: /create an account/i })).toHaveAttribute('href', '/auth/new-user');
  });
});

describe('SignInPage legal notice (issue #473 AC5)', () => {
  beforeEach(() => {
    push.mockReset();
    mockSignIn.mockReset();
    sessionStatus = 'unauthenticated';
    search = new URLSearchParams();
  });

  it('links the Terms and Privacy Policy from the sign-in flow', () => {
    render(<SignInPage />);
    expect(screen.getByRole('link', { name: /terms of service/i })).toHaveAttribute(
      'href',
      '/legal/terms',
    );
    expect(screen.getByRole('link', { name: /privacy policy/i })).toHaveAttribute(
      'href',
      '/legal/privacy',
    );
  });
});

// Auth.js sends a failed sign-in back to this page as `?error=<type>`. The page
// used to ignore it, so a refused sign-in looked like nothing had happened.
describe('SignInPage sign-in errors', () => {
  beforeEach(() => {
    sessionStatus = 'unauthenticated';
  });

  it('explains an email that is registered with another provider', () => {
    search = new URLSearchParams({ error: 'OAuthAccountNotLinked' });
    render(<SignInPage />);
    expect(screen.getByRole('alert')).toHaveTextContent(
      'This email already has a SheetPredict account. Sign in the way you did before (for example, with Google).',
    );
  });

  // #1300: Microsoft leaves out an address whose domain is unverified; auth.ts
  // refuses that sign-in and sends it here.
  it('explains a sign-in that brought no email address', () => {
    search = new URLSearchParams({ error: 'NoEmail' });
    render(<SignInPage />);
    expect(screen.getByRole('alert')).toHaveTextContent(/did not share a verified email address/i);
  });

  it('shows a generic message for any other error, never the raw parameter', () => {
    search = new URLSearchParams({ error: '<b>SomethingElse</b>' });
    render(<SignInPage />);
    const alert = screen.getByRole('alert');
    expect(alert).toHaveTextContent(/sign-in failed/i);
    expect(alert).not.toHaveTextContent('SomethingElse');
  });

  // A plain-object lookup resolves these to Object.prototype members, which
  // React cannot render: `?error=__proto__` used to crash the page.
  it.each(['__proto__', 'toString', 'constructor'])(
    'treats the inherited key %s as an unknown error',
    (key) => {
      search = new URLSearchParams({ error: key });
      render(<SignInPage />);
      expect(screen.getByRole('alert')).toHaveTextContent(/sign-in failed/i);
    },
  );

  it('shows nothing when there is no error', () => {
    search = new URLSearchParams();
    render(<SignInPage />);
    expect(screen.queryByRole('alert')).toBeNull();
  });
});

// Production runs Google only (its server has no GitHub pair); the page reads that per
// request, as auth.ts does when it registers the providers.
describe('SignInPage providers', () => {
  beforeEach(() => {
    sessionStatus = 'unauthenticated';
    search = new URLSearchParams();
  });

  afterEach(() => {
    jest.restoreAllMocks();
  });

  it('offers GitHub and Microsoft where the server has them (development and test)', () => {
    render(<SignInPage />);
    expect(screen.getByRole('button', { name: /Continue with GitHub/i })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Continue with Microsoft/i })).toBeInTheDocument();
  });

  it('signs in with the Microsoft Entra ID provider and the sanitized callback', () => {
    search = new URLSearchParams({ callbackUrl: 'https://evil.example' });
    render(<SignInPage />);
    fireEvent.click(screen.getByRole('button', { name: /Continue with Microsoft/i }));
    expect(mockSignIn).toHaveBeenCalledWith('microsoft-entra-id', { callbackUrl: '/upload' });
  });

  it('offers Microsoft in production only where the server has the pair', () => {
    jest.replaceProperty(process, 'env', {
      ...process.env,
      NODE_ENV: 'production',
      MICROSOFT_CLIENT_ID: 'id',
      MICROSOFT_CLIENT_SECRET: '',
    });
    const { unmount } = render(<SignInPage />);
    expect(screen.queryByRole('button', { name: /Continue with Microsoft/i })).toBeNull();
    unmount();
    jest.replaceProperty(process, 'env', { ...process.env, MICROSOFT_CLIENT_SECRET: 'secret' });
    render(<SignInPage />);
    expect(screen.getByRole('button', { name: /Continue with Microsoft/i })).toBeInTheDocument();
  });

  it('offers Google alone where the server has no GitHub pair', () => {
    jest.replaceProperty(process, 'env', {
      ...process.env,
      NODE_ENV: 'production',
      GITHUB_ID: '',
      GITHUB_SECRET: '',
      MICROSOFT_CLIENT_ID: '',
      MICROSOFT_CLIENT_SECRET: '',
    });
    render(<SignInPage />);
    expect(screen.getByRole('button', { name: /Continue with Google/i })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Continue with GitHub/i })).toBeNull();
    expect(screen.queryByRole('button', { name: /Continue with Microsoft/i })).toBeNull();
  });
});
