/**
 * The pages Auth.js sends a visitor to, shared by `auth.ts` and the tests that
 * drive Auth.js itself (`__tests__/lib/firstSignInLanding.test.ts`).
 *
 * `newUser` is where Auth.js sends a user it has just created, instead of the
 * callback URL. It is the dashboard, which starts onboarding for a new user
 * (`useOnboardingRedirect`). Never a page under /auth/: /auth/new-user is the
 * sign-up form, and landing there signed in read as "sign up again", so every
 * first sign-in took two clicks. The sign-in page links the sign-up form instead.
 */
export const AUTH_PAGES = {
  signIn: '/auth/signin',
  signOut: '/auth/signout',
  newUser: '/dashboard',
  error: '/auth/error',
} as const;
