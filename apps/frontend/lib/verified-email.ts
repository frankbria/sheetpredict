import type { MongoClient } from 'mongodb'

/** A NextAuth adapter user id: the hex of a Mongo ObjectId. */
const OBJECT_ID_HEX = /^[0-9a-f]{24}$/i

/**
 * The address a provider vouched for on this sign-in, lower-cased, or null.
 *
 * Only Google says so today, through its `email_verified` claim: a Google account
 * holds an address only once its owner has proved they receive mail there, and a
 * university's own Google Workspace domain is verified by the university. GitHub
 * and anything else answer null: they leave what an earlier sign-in recorded alone.
 */
export function verifiedAddress(provider: string | undefined, profile: unknown): string | null {
  if (provider !== 'google' || !profile || typeof profile !== 'object') return null
  const { email, email_verified: verified } = profile as Record<string, unknown>
  return verified === true && typeof email === 'string' ? email.trim().toLowerCase() : null
}

/**
 * The Google Workspace domain that manages this account (Google's `hd` claim),
 * lower-cased, or null for a personal Google account or another provider. A
 * university's own Workspace account carries it; a personal Google account made on
 * a university address does not, and keeps its verified address after its owner
 * leaves, so the backend can tell the two apart.
 */
export function workspaceDomain(provider: string | undefined, profile: unknown): string | null {
  if (provider !== 'google' || !profile || typeof profile !== 'object') return null
  const { hd } = profile as Record<string, unknown>
  return typeof hd === 'string' && hd.trim() ? hd.trim().toLowerCase() : null
}

/**
 * Record on the NextAuth `users` row the address Google vouched for, and the
 * Workspace domain that manages the account (`verified_email_workspace`, null for a
 * personal Google account), which is what
 * makes an account eligible for the Academic plan (`apps/backend/app/billing/academic.py`
 * reads `verified_email`). A Google sign-in that vouches for nothing clears it, so
 * the record always says what Google said last. Other providers change nothing.
 *
 * Never throws: sign-in must not fail because this did. The adapter's own client is
 * used, so this writes the database the adapter writes (`MONGODB_DB`).
 */
export async function recordVerifiedEmail(
  client: MongoClient,
  userId: string | undefined,
  provider: string | undefined,
  profile: unknown,
): Promise<void> {
  if (provider !== 'google' || !userId || !OBJECT_ID_HEX.test(userId)) return
  const address = verifiedAddress(provider, profile)
  const workspace = workspaceDomain(provider, profile)
  const update = address
    ? {
        $set: {
          verified_email: address,
          verified_email_provider: provider,
          verified_email_workspace: workspace,
          verified_email_at: new Date(),
        },
      }
    : { $unset: { verified_email: '', verified_email_provider: '', verified_email_workspace: '', verified_email_at: '' } }
  try {
    // Loaded here, not at the top, for the reason given in lib/account-exists.ts.
    const { ObjectId } = await import('mongodb')
    await client.db(process.env.MONGODB_DB).collection('users').updateOne({ _id: new ObjectId(userId) }, update)
  } catch (err) {
    console.error('[auth] could not record the verified address:', err)
  }
}
