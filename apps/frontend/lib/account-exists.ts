import type { MongoClient } from 'mongodb'

/** A NextAuth adapter user id: the hex of a Mongo ObjectId. */
const OBJECT_ID_HEX = /^[0-9a-f]{24}$/i

/**
 * How often a signed-in session re-checks that its account still exists (#1298).
 *
 * Sessions are JWTs: closing an account deletes the NextAuth `users` row, but a
 * cookie on another device would go on minting API tokens for the closed id until
 * it expired. The `jwt` callback runs this check at most once per interval and
 * ends the session (returns null) once the account is gone, so a closed account
 * is signed out everywhere within this many seconds, plus the API token's own
 * lifetime for a token already handed out.
 */
export const ACCOUNT_CHECK_INTERVAL_SECONDS = 5 * 60

/** Whether a session last checked at `checkedAt` (epoch seconds) is due another check. */
export function accountCheckDue(checkedAt: unknown, now: number): boolean {
  return typeof checkedAt !== 'number' || now - checkedAt >= ACCOUNT_CHECK_INTERVAL_SECONDS
}

/**
 * False only when the account is known to be gone.
 *
 * True for an id that is not an ObjectId (the development and test credentials
 * identities have no `users` row), and when the database cannot be asked: a
 * database blip must not sign every user out. The adapter's own client is used,
 * so this reads the same database the adapter writes (`MONGODB_DB`).
 */
export async function accountExists(client: MongoClient, userId: string): Promise<boolean> {
  if (!OBJECT_ID_HEX.test(userId)) return true
  try {
    // Loaded here, not at the top: auth.ts imports this module, and every suite
    // that loads auth.ts would otherwise load the driver (and bson's browser
    // ESM build under jsdom) just to be imported.
    const { ObjectId } = await import('mongodb')
    const found = await client
      .db(process.env.MONGODB_DB)
      .collection('users')
      .findOne({ _id: new ObjectId(userId) }, { projection: { _id: 1 } })
    return found !== null
  } catch (err) {
    console.error('[auth] could not check that the account exists:', err)
    return true
  }
}
