/**
 * The pages Auth.js sends a visitor to, shared by `auth.ts` and the tests that
 * drive Auth.js itself (`__tests__/lib/firstSignInLanding.test.ts`).
 *
 * `newUser` is where Auth.js sends a user it has just created, instead of the
 * callback URL. It is the dashboard, which starts onboarding for a new user
 * (`useOnboardingRedirect`). Never a page under /auth/: /auth/new-user is the
 * sign-up form, and landing there signed in read as "sign up again", so every
 * first sign-in took two clicks. The sign-in page links the sign-up form instead.
 *
 * Trade-off, on purpose: a brand-new user does not land on the page they started
 * from. Auth.js appends it as `/dashboard?callbackUrl=…`, but onboarding comes
 * first and the dashboard does not read it. (The old sign-up landing lost it too.)
 * A returning user always lands on their callback URL.
 */
export const AUTH_PAGES = {
  signIn: '/auth/signin',
  signOut: '/auth/signout',
  newUser: '/dashboard',
  error: '/auth/error',
} as const;
