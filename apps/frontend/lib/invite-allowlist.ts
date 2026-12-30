// frontend/lib/invite-allowlist.ts
//
// Signup gate (issues #261, #768).
//
// `SIGNUP_MODE=invite|open` decides who may sign in; the FastAPI backend reads
// the same two variables and mirrors this check as defense-in-depth
// (app/config.py::resolve_signup_mode / signup_admits). Keep the two in step.
//
// Unset used to mean "open" whenever `INVITE_ALLOWLIST` was also empty, so
// opening signup was one deleted variable. Now unset in production is `invite`
// (fails closed, like the admin allowlist), and invite mode with an empty list
// admits nobody. Dev/test with nothing set stays open so local runs and e2e
// need no configuration.

export type SignupMode = 'invite' | 'open';

type SignupEnv = Record<string, string | undefined>;

/** Parse a comma-separated allowlist into a lowercased, trimmed set of emails. */
export function parseAllowlist(raw: string | undefined | null): Set<string> {
  if (!raw) return new Set();
  return new Set(
    raw
      .split(',')
      .map((e) => e.trim().toLowerCase())
      .filter(Boolean),
  );
}

/**
 * Which signup model applies. An explicit `invite`/`open` wins; unset in
 * production is `invite`; unset in dev/test is `invite` only if an allowlist is
 * configured; any other value is a typo and fails closed to `invite`.
 */
export function resolveSignupMode(
  raw: string | undefined | null,
  allowlist: Set<string>,
  production: boolean,
): SignupMode {
  const value = (raw ?? '').trim().toLowerCase();
  if (value === 'invite' || value === 'open') return value;
  if (value || production) return 'invite';
  return allowlist.size > 0 ? 'invite' : 'open';
}

/** The signup mode for `env` (defaults to this process's environment). */
export function signupMode(env: SignupEnv = process.env): SignupMode {
  return resolveSignupMode(
    env.SIGNUP_MODE,
    parseAllowlist(env.INVITE_ALLOWLIST),
    env.NODE_ENV === 'production',
  );
}

/**
 * What to say at startup about the signup mode in production, or null (#768, #880).
 * "open" is deliberate, and invite mode with nobody on the list admits nobody, which a
 * hand-run compose up reaches without the deploy preflight. Never names anyone.
 */
export function signupModeWarning(env: SignupEnv = process.env): string | null {
  if (env.NODE_ENV !== 'production') return null;
  if (signupMode(env) === 'open') {
    return '[auth] Signup mode: OPEN — any Google, GitHub or Microsoft account may sign up (SIGNUP_MODE=open)';
  }
  if (parseAllowlist(env.INVITE_ALLOWLIST).size === 0) {
    return '[auth] Signup mode: invite, and INVITE_ALLOWLIST is empty: nobody can sign in';
  }
  return null;
}

/**
 * Decide whether a sign-in attempt passes the signup gate.
 *
 * Open mode admits everyone. Invite mode admits a federated OAuth sign-in whose
 * attested email is on the allowlist. The credentials provider (registered only
 * in dev/test) self-attests its email, so it must never satisfy the email gate —
 * it passes only in open mode.
 *
 * @param env defaults to `process.env` (injectable for tests).
 */
export function isSignInAllowed(
  provider: string | null | undefined,
  email: string | null | undefined,
  env: SignupEnv = process.env,
): boolean {
  if (signupMode(env) === 'open') return true;
  if (provider === 'credentials' || !email) return false;
  return parseAllowlist(env.INVITE_ALLOWLIST).has(email.trim().toLowerCase());
}

/** Where a sign-in that brought no email address is sent: the sign-in page explains it. */
export const NO_EMAIL_SIGN_IN = '/auth/signin?error=NoEmail';

/** The provider id of Microsoft Entra ID sign-in (#1300). */
export const MICROSOFT_PROVIDER = 'microsoft-entra-id';

/**
 * The address a sign-in may be known by, or null.
 *
 * Google and GitHub vouch for the address they send. Microsoft does not: with the
 * multi-tenant `common` issuer, any tenant's admin can set a user's email to any
 * address (the "nOAuth" pattern), which would then pass the invite and admin lists.
 * So a Microsoft address counts only when it is the token's `email` claim and the
 * `xms_edov` claim ("email domain owner verified", an optional claim the app
 * registration must request) is `true`. Without both, Microsoft gives no address.
 */
export function trustedEmail(
  provider: string | null | undefined,
  email: string | null | undefined,
  profile: unknown,
): string | null {
  const address = email?.trim();
  if (!address) return null;
  if (provider !== MICROSOFT_PROVIDER) return address;
  const claims = profile && typeof profile === 'object' ? (profile as Record<string, unknown>) : {};
  // `xms_edov` vouches for the `email` claim only, so the address must be that claim
  // (never `preferred_username` or the UPN), and the one the account will store. The
  // claim is a JSON boolean; nothing else counts.
  const claimed = typeof claims.email === 'string' ? claims.email.trim() : '';
  return claims.xms_edov === true && claimed.toLowerCase() === address.toLowerCase() ? address : null;
}

/**
 * The `signIn` callback's answer: refuse a sign-in without an address it can be
 * known by (`trustedEmail`), then apply the signup gate.
 *
 * An account needs an address (the invite and admin lists, receipts and job emails
 * all go by it). Even open mode must not create an account without a trusted one.
 * The redirect, not `false`, so the person is told why, not shown "Opening soon".
 */
export function signInDecision(
  provider: string | null | undefined,
  email: string | null | undefined,
  profile: unknown,
  env: SignupEnv = process.env,
): boolean | string {
  const address = trustedEmail(provider, email, profile);
  if (!address) return NO_EMAIL_SIGN_IN;
  return isSignInAllowed(provider, address, env);
}
