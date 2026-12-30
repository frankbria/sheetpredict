/**
 * Signup gate — SIGNUP_MODE + invite allowlist (issues #261, #768).
 *
 * Mirrors apps/backend/tests/test_security/test_invite_allowlist.py: an explicit
 * mode wins, unset fails CLOSED in production, dev keeps the legacy default.
 */

import {
  parseAllowlist,
  resolveSignupMode,
  isSignInAllowed,
  signupModeWarning,
  signInDecision,
  trustedEmail,
  MICROSOFT_PROVIDER,
  NO_EMAIL_SIGN_IN,
} from '@/lib/invite-allowlist';

describe('parseAllowlist', () => {
  it('returns an empty set for unset/empty input', () => {
    expect(parseAllowlist(undefined).size).toBe(0);
    expect(parseAllowlist('').size).toBe(0);
    expect(parseAllowlist('   ').size).toBe(0);
  });

  it('splits, trims, lowercases, and drops blanks', () => {
    const set = parseAllowlist(' Alice@Example.com , bob@example.com ,, ');
    expect(set.has('alice@example.com')).toBe(true);
    expect(set.has('bob@example.com')).toBe(true);
    expect(set.size).toBe(2);
  });
});

describe('resolveSignupMode', () => {
  const none = new Set<string>();

  it('an explicit value wins in every environment', () => {
    for (const prod of [true, false]) {
      expect(resolveSignupMode('open', none, prod)).toBe('open');
      expect(resolveSignupMode(' Invite ', none, prod)).toBe('invite');
    }
  });

  it('unset in production is invite (fails closed)', () => {
    expect(resolveSignupMode(undefined, none, true)).toBe('invite');
    expect(resolveSignupMode('  ', none, true)).toBe('invite');
  });

  it('unset in dev keeps the legacy behaviour', () => {
    expect(resolveSignupMode(undefined, none, false)).toBe('open');
    expect(resolveSignupMode(undefined, new Set(['a@x.com']), false)).toBe('invite');
  });

  it('an unknown value fails closed', () => {
    expect(resolveSignupMode('opne', none, false)).toBe('invite');
  });
});

describe('isSignInAllowed', () => {
  const invite = { SIGNUP_MODE: 'invite', INVITE_ALLOWLIST: 'alice@example.com', NODE_ENV: 'production' };

  it('invite mode checks OAuth sign-ins against the allowlist by email', () => {
    expect(isSignInAllowed('google', 'alice@example.com', invite)).toBe(true);
    expect(isSignInAllowed('google', 'ALICE@example.com', invite)).toBe(true);
    expect(isSignInAllowed('github', 'eve@evil.com', invite)).toBe(false);
    expect(isSignInAllowed('github', null, invite)).toBe(false);
  });

  it('invite mode with an empty allowlist admits nobody', () => {
    expect(isSignInAllowed('google', 'alice@example.com', { ...invite, INVITE_ALLOWLIST: '' })).toBe(false);
  });

  it('production with nothing set admits nobody', () => {
    expect(isSignInAllowed('google', 'eve@evil.com', { NODE_ENV: 'production' })).toBe(false);
  });

  it('open mode admits any OAuth account', () => {
    expect(isSignInAllowed('google', 'eve@evil.com', { SIGNUP_MODE: 'open', NODE_ENV: 'production' })).toBe(true);
  });

  it('rejects the credentials provider in invite mode, even with an allowlisted email', () => {
    // The credentials provider self-attests its email, so it must never
    // satisfy the email gate.
    expect(isSignInAllowed('credentials', 'alice@example.com', invite)).toBe(false);
  });

  it('allows the credentials provider in dev/test with nothing set', () => {
    expect(isSignInAllowed('credentials', 'test@narrativeml.com', { NODE_ENV: 'test' })).toBe(true);
    expect(isSignInAllowed('credentials', 'test@narrativeml.com', { NODE_ENV: 'development' })).toBe(true);
  });

  it('treats a null/undefined provider as the OAuth (email) path', () => {
    expect(isSignInAllowed(null, 'alice@example.com', invite)).toBe(true);
    expect(isSignInAllowed(undefined, 'eve@evil.com', invite)).toBe(false);
  });

  it('reads process.env by default', () => {
    const prev = { ...process.env };
    process.env.SIGNUP_MODE = 'invite';
    process.env.INVITE_ALLOWLIST = 'alice@example.com';
    try {
      expect(isSignInAllowed('google', 'alice@example.com')).toBe(true);
      expect(isSignInAllowed('google', 'eve@evil.com')).toBe(false);
    } finally {
      process.env = prev;
    }
  });
});

// #880: invite mode with nobody on the list admits nobody, and the startup log says so.
// #1300: an account is never made without an address it can be known by. Microsoft's
// email claim can be set to anything by a tenant admin, so it counts only with the
// xms_edov (email domain owner verified) claim; in either mode, the person is told why.
describe('trustedEmail', () => {
  it('takes Google and GitHub addresses as sent, trimmed', () => {
    expect(trustedEmail('google', ' alice@example.com ', {})).toBe('alice@example.com');
    expect(trustedEmail('github', 'alice@example.com', undefined)).toBe('alice@example.com');
  });

  it('takes a Microsoft address that is the email claim, with xms_edov true', () => {
    expect(trustedEmail(MICROSOFT_PROVIDER, 'alice@uni.example', { email: 'Alice@Uni.example', xms_edov: true })).toBe(
      'alice@uni.example',
    );
  });

  it.each([
    ['no xms_edov', { email: 'admin@example.com' }],
    ['xms_edov false', { email: 'admin@example.com', xms_edov: false }],
    ['xms_edov 1', { email: 'admin@example.com', xms_edov: 1 }],
    ['xms_edov "true"', { email: 'admin@example.com', xms_edov: 'true' }],
    ['xms_edov "1"', { email: 'admin@example.com', xms_edov: '1' }],
    // xms_edov vouches for the email claim only: an address from anywhere else
    // (preferred_username, the UPN) is tenant-controlled.
    ['no email claim (only preferred_username)', { preferred_username: 'admin@example.com', xms_edov: true }],
    ['a different email claim', { email: 'someone@uni.example', xms_edov: true }],
    ['no profile', undefined],
    ['a non-object profile', 'xms_edov'],
  ])('refuses a Microsoft address with %s', (_label, profile) => {
    expect(trustedEmail(MICROSOFT_PROVIDER, 'admin@example.com', profile)).toBeNull();
  });

  it.each([undefined, null, '', '   '])('has no address when none came (%p)', (email) => {
    expect(trustedEmail('google', email, {})).toBeNull();
    expect(trustedEmail(MICROSOFT_PROVIDER, email, { email: 'alice@uni.example', xms_edov: true })).toBeNull();
  });
});

describe('signInDecision', () => {
  const invite = { SIGNUP_MODE: 'invite', INVITE_ALLOWLIST: 'alice@example.com', NODE_ENV: 'production' };
  const open = { SIGNUP_MODE: 'open', NODE_ENV: 'production' };
  const verified = (email: string) => ({ email, xms_edov: true });

  it.each([undefined, null, '', '   '])('sends a sign-in with no address (%p) to the explanation, even in open mode', (email) => {
    expect(signInDecision(MICROSOFT_PROVIDER, email, verified('alice@example.com'), open)).toBe(NO_EMAIL_SIGN_IN);
    expect(signInDecision('google', email, {}, invite)).toBe(NO_EMAIL_SIGN_IN);
  });

  // The nOAuth case: an invited (or admin) address set by another tenant's admin.
  it('refuses an unverified Microsoft address even when it is on the invite list', () => {
    expect(signInDecision(MICROSOFT_PROVIDER, 'alice@example.com', { email: 'alice@example.com' }, invite)).toBe(NO_EMAIL_SIGN_IN);
    expect(
      signInDecision(MICROSOFT_PROVIDER, 'alice@example.com', { email: 'alice@example.com', xms_edov: false }, open),
    ).toBe(NO_EMAIL_SIGN_IN);
  });

  it('points at the sign-in page with the NoEmail error', () => {
    expect(NO_EMAIL_SIGN_IN).toBe('/auth/signin?error=NoEmail');
  });

  it('otherwise applies the signup gate unchanged', () => {
    expect(signInDecision(MICROSOFT_PROVIDER, 'alice@example.com', verified('alice@example.com'), invite)).toBe(true);
    expect(signInDecision(MICROSOFT_PROVIDER, 'eve@example.com', verified('eve@example.com'), invite)).toBe(false);
    expect(signInDecision(MICROSOFT_PROVIDER, 'eve@example.com', verified('eve@example.com'), open)).toBe(true);
    expect(signInDecision('google', 'alice@example.com', {}, invite)).toBe(true);
    expect(signInDecision('credentials', 'alice@example.com', {}, invite)).toBe(false);
  });
});

describe('signupModeWarning', () => {
  const production = { NODE_ENV: 'production' } as const;

  it('says nobody can sign in when invite mode has an empty list', () => {
    expect(signupModeWarning({ ...production, SIGNUP_MODE: 'invite', INVITE_ALLOWLIST: '' })).toMatch(
      /INVITE_ALLOWLIST is empty: nobody can sign in/,
    );
  });

  it('says nothing for invite mode with a list, and never names anyone', () => {
    const env = { ...production, SIGNUP_MODE: 'invite', INVITE_ALLOWLIST: 'alice@example.com' };
    expect(signupModeWarning(env)).toBeNull();
  });

  it('keeps the open-mode warning', () => {
    expect(signupModeWarning({ ...production, SIGNUP_MODE: 'open' })).toMatch(/Signup mode: OPEN/);
  });

  it('says nothing outside production, where the defaults are deliberate', () => {
    expect(signupModeWarning({ NODE_ENV: 'development', SIGNUP_MODE: 'invite', INVITE_ALLOWLIST: '' })).toBeNull();
  });
});

