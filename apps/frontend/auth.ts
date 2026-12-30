// frontend/auth.ts

import NextAuth from "next-auth"
import { MongoDBAdapter } from "@auth/mongodb-adapter"
import GoogleProvider from "next-auth/providers/google"
import GitHubProvider from "next-auth/providers/github"
import MicrosoftEntraID from "next-auth/providers/microsoft-entra-id"
import CredentialsProvider from "next-auth/providers/credentials"
import client from "./lib/db"
import { mintApiToken } from "./lib/api-token"
import { signInDecision, signupModeWarning } from "./lib/invite-allowlist"
import { isAdminEmail } from "./lib/admin-allowlist"
import {
  assertAuthConfig,
  assertDatabaseConfig,
  githubSignInEnabled,
  microsoftSignInEnabled,
} from "./lib/auth-config"
import { resolveExtraTestIdentity } from "./lib/test-credentials"
import { recordAccountCreated } from "./lib/product-events"
import { recordVerifiedEmail } from "./lib/verified-email"
import { accountCheckDue, accountExists } from "./lib/account-exists"

// Fail fast (issue #271): in production, refuse to start when OAuth creds or
// NEXTAUTH_SECRET are missing instead of silently running with dummy/weak auth.
// No-op in development/test, where the dummy fallbacks below are intentional.
assertAuthConfig()
assertDatabaseConfig()
// Open signup, and invite mode with nobody on the list, are said out loud (#768, #880).
const signupWarning = signupModeWarning()
if (signupWarning) console.warn(signupWarning)

// Development mode flag
const isDevelopment = process.env.NODE_ENV === 'development'

const providers = []

// Add credentials provider for E2E testing and development
// This allows test users to authenticate without OAuth
if (isDevelopment || process.env.NODE_ENV === 'test') {
  providers.push(
    CredentialsProvider({
      id: 'credentials',
      name: 'Test User',
      credentials: {
        email: { label: "Email", type: "email", placeholder: "test@example.com" },
        password: { label: "Password", type: "password" }
      },
      async authorize(credentials) {
        // Accept specific test user credentials
        const testEmail = process.env.TEST_USER_EMAIL || 'test@narrativeml.com'
        const testPassword = process.env.TEST_USER_PASSWORD || 'test-password-123'

        if (
          credentials?.email === testEmail &&
          credentials?.password === testPassword
        ) {
          return {
            id: 'test-user-12345',
            email: testEmail,
            name: 'Test User',
            image: null,
          }
        }
        // The other dev/test identities: the admin for the /admin smoke spec (#613)
        // and the isolated e2e users (#743). Each exists only when its variables are set.
        return resolveExtraTestIdentity(
          typeof credentials?.email === 'string' ? credentials.email : undefined,
          typeof credentials?.password === 'string' ? credentials.password : undefined,
        )
      }
    })
  )
}

// Google always; GitHub and Microsoft only where this deployment offers them.
providers.push(
  GoogleProvider({
    clientId: process.env.GOOGLE_CLIENT_ID || 'dummy-client-id',
    clientSecret: process.env.GOOGLE_CLIENT_SECRET || 'dummy-client-secret',
  }),
)
if (githubSignInEnabled()) {
  providers.push(
    GitHubProvider({
      clientId: process.env.GITHUB_ID || 'dummy-client-id',
      clientSecret: process.env.GITHUB_SECRET || 'dummy-client-secret',
    }),
  )
}
// Microsoft (#1300): the `common` issuer, so work, school and personal accounts all
// sign in. Any tenant can put any address in the email claim, so signInDecision
// accepts a Microsoft address only with the `xms_edov` claim (domain owner verified)
// and refuses the sign-in otherwise. Never link accounts by email here
// (`allowDangerousEmailAccountLinking`): the same address on another provider gets
// OAuthAccountNotLinked, which the sign-in page explains.
if (microsoftSignInEnabled()) {
  providers.push(
    MicrosoftEntraID({
      clientId: process.env.MICROSOFT_CLIENT_ID || 'dummy-client-id',
      clientSecret: process.env.MICROSOFT_CLIENT_SECRET || 'dummy-client-secret',
      issuer: 'https://login.microsoftonline.com/common/v2.0',
    }),
  )
}

export const { handlers, signIn, signOut, auth } = NextAuth({
  // Name the database explicitly, matching the backend convention (bare
  // MONGODB_URI + separate MONGODB_DB, see main.py's `client[db_name]`).
  // Without this the adapter calls `client.db(undefined)`, which falls back to
  // the URI's default database — and to `test` when the URI has no path at all.
  // Undefined here reproduces exactly that old behaviour, so environments that
  // still carry the database in the URI are unaffected.
  adapter: MongoDBAdapter(client, { databaseName: process.env.MONGODB_DB }),
  providers,
  session: {
    strategy: "jwt",
  },
  callbacks: {
    async jwt({ token, user, account, isNewUser }) {
      // Initial sign in
      if (account && user) {
        // Deliberately NOT persisting account.access_token: that is the OAuth
        // provider's credential. Nothing here calls Google/GitHub on the user's
        // behalf, and exposing it to the browser led to it being forwarded to
        // our own backend as the bearer (#527).
        return {
          ...token,
          id: user.id,
          isNewUser: isNewUser, // Track if this is a new user
        }
      }
      
      // Existing sessions: a JWT issued before #527 still carries the provider
      // access token as a claim, and this path used to return it untouched until
      // the cookie expired. Strip it on every read so the cleanup is not gated on
      // a re-login (codex review).
      const { accessToken: _legacy, access_token: _legacySnake, ...rest } = token as Record<string, unknown>
      void _legacy
      void _legacySnake
      // A closed account (#1298) has no `users` row: end the session (null clears
      // the cookie and mints no API token). Checked once per interval, not per read.
      const now = Math.floor(Date.now() / 1000)
      if (typeof rest.id === 'string' && accountCheckDue(rest.accountCheckedAt, now)) {
        if (!(await accountExists(client, rest.id))) return null
        rest.accountCheckedAt = now
      }
      return rest
    },
    async session({ session, token }) {
      if (session?.user) {
        session.user.id = token.id as string
      }
      // Server-computed admin flag (issue #477): the client cannot read
      // ADMIN_EMAILS, so the sidebar shows the Admin link from this. It is UX
      // only — middleware.ts guards the /admin route independently.
      session.isAdmin = isAdminEmail(token.email)
      // Mint a backend-verifiable HS256 JWT (sub=userId) so API calls
      // authenticate under SKIP_AUTH=false. Best-effort: a missing secret
      // must not crash session reads (the backend then returns 401).
      if (token.id) {
        try {
          // Carry the email claim so the backend can mirror the invite gate.
          session.apiToken = mintApiToken(
            token.id as string,
            token.email as string | null | undefined,
          )
        } catch (err) {
          // Don't crash session reads, but surface the cause — otherwise a
          // misconfigured secret silently 401s every API call with no signal.
          console.error('[auth] mintApiToken failed:', err)
          session.apiToken = undefined
        }
      }
      return session
    },
    async signIn({ user, account, profile }) {
      // Signup gate (#261, #768). Runs server-side in NextAuth, so a rejected
      // user never gets a session or a minted API token — the primary control;
      // the FastAPI backend mirrors it as defense-in-depth. Returning false
      // redirects to /auth/error?error=AccessDenied. SIGNUP_MODE decides:
      // `open` admits everyone, `invite` only INVITE_ALLOWLIST emails; unset in
      // production is `invite` (see lib/invite-allowlist.ts). A sign-in that
      // brought no trusted email address is refused first, with its own message.
      return signInDecision(account?.provider, user?.email, profile)
    },
  },
  events: {
    // Funnel telemetry (#769): the only server-side moment that knows an account
    // was just created. Best-effort; see lib/product-events.ts.
    async createUser({ user }) {
      if (user.id) await recordAccountCreated(client, user.id)
    },
    // Academic eligibility: what the provider vouched for on this sign-in
    // (lib/verified-email.ts). Best-effort, like the telemetry above.
    async signIn({ user, account, profile }) {
      await recordVerifiedEmail(client, user.id, account?.provider, profile)
    },
  },
  secret: process.env.NEXTAUTH_SECRET,
  pages: {
    signIn: '/auth/signin',
    signOut: '/auth/signout',
    // A first sign-in lands on the dashboard, which sends a new user into onboarding
    // (useOnboardingRedirect). Never a page under /auth/: /auth/new-user is the
    // sign-up form, and landing there signed in read as "sign up again".
    newUser: '/dashboard',
    error: '/auth/error',
  },
})
