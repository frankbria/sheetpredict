/**
 * @jest-environment node
 */
/**
 * A closed account is signed out everywhere (#1298).
 *
 * Sessions are JWTs, so closing an account (which deletes its `users` row) does not
 * end a session on another device by itself. The `jwt` callback re-checks, once per
 * interval, that the account still exists and returns null when it does not, which
 * clears the cookie and mints no API token.
 */
import type { MongoClient } from 'mongodb'
import { ObjectId } from 'mongodb'
import {
  ACCOUNT_CHECK_INTERVAL_SECONDS,
  accountCheckDue,
  accountExists,
} from '@/lib/account-exists'

function fakeClient(findOne: jest.Mock) {
  const collection = jest.fn(() => ({ findOne }))
  const db = jest.fn(() => ({ collection }))
  return { client: { db } as unknown as MongoClient, db, collection }
}

const ID = new ObjectId().toHexString()

describe('accountExists', () => {
  const previousDb = process.env.MONGODB_DB
  beforeEach(() => {
    process.env.MONGODB_DB = 'narrative'
  })
  afterAll(() => {
    process.env.MONGODB_DB = previousDb
  })

  it('looks the user up by ObjectId in the adapter database', async () => {
    const findOne = jest.fn().mockResolvedValue({ _id: 'x' })
    const { client, db, collection } = fakeClient(findOne)

    await expect(accountExists(client, ID)).resolves.toBe(true)

    expect(db).toHaveBeenCalledWith('narrative')
    expect(collection).toHaveBeenCalledWith('users')
    expect(findOne.mock.calls[0][0]._id.toHexString()).toBe(ID)
  })

  it('is false once the users row is gone', async () => {
    const { client } = fakeClient(jest.fn().mockResolvedValue(null))

    await expect(accountExists(client, ID)).resolves.toBe(false)
  })

  it('keeps the session when the database cannot be asked', async () => {
    const spy = jest.spyOn(console, 'error').mockImplementation(() => {})
    const { client } = fakeClient(jest.fn().mockRejectedValue(new Error('mongo down')))

    await expect(accountExists(client, ID)).resolves.toBe(true)
    spy.mockRestore()
  })

  it('treats a development identity (not an ObjectId) as existing without asking', async () => {
    const findOne = jest.fn()
    const { client } = fakeClient(findOne)

    await expect(accountExists(client, 'dev-user-default')).resolves.toBe(true)
    expect(findOne).not.toHaveBeenCalled()
  })
})

describe('accountCheckDue', () => {
  it('is due with no record, and again once the interval has passed', () => {
    expect(accountCheckDue(undefined, 1000)).toBe(true)
    expect(accountCheckDue(1000, 1000 + ACCOUNT_CHECK_INTERVAL_SECONDS - 1)).toBe(false)
    expect(accountCheckDue(1000, 1000 + ACCOUNT_CHECK_INTERVAL_SECONDS)).toBe(true)
  })
})

// auth.ts wiring: the jwt callback ends the session of a closed account.
jest.mock('@auth/mongodb-adapter', () => ({ MongoDBAdapter: jest.fn(() => ({})) }), {
  virtual: true,
})
jest.mock('next-auth', () => ({
  __esModule: true,
  default: jest.fn(() => ({ handlers: {}, signIn: jest.fn(), signOut: jest.fn(), auth: jest.fn() })),
}))
const provider = { __esModule: true, default: jest.fn(() => ({ id: 'stub' })) }
jest.mock('next-auth/providers/google', () => provider, { virtual: true })
jest.mock('next-auth/providers/github', () => provider, { virtual: true })
jest.mock('next-auth/providers/credentials', () => provider, { virtual: true })
jest.mock('@/lib/db', () => ({ __esModule: true, default: { adapterClient: true } }))

type Jwt = (args: { token: Record<string, unknown> }) => Promise<Record<string, unknown> | null>

function jwtCallback(exists: jest.Mock): Jwt {
  let config: { callbacks?: { jwt?: Jwt } } = {}
  jest.isolateModules(() => {
    jest.doMock('@/lib/account-exists', () => ({
      ...jest.requireActual('@/lib/account-exists'),
      accountExists: exists,
    }))
    const NextAuth = require('next-auth').default as jest.Mock
    NextAuth.mockClear()
    require('@/auth')
    config = NextAuth.mock.calls[0][0]
  })
  return config.callbacks!.jwt!
}

describe('auth.ts jwt callback', () => {
  it('ends the session once the account is gone', async () => {
    const exists = jest.fn().mockResolvedValue(false)

    await expect(jwtCallback(exists)({ token: { id: ID } })).resolves.toBeNull()
    expect(exists).toHaveBeenCalledWith({ adapterClient: true }, ID)
  })

  it('keeps a live account and does not ask again within the interval', async () => {
    const exists = jest.fn().mockResolvedValue(true)
    const jwt = jwtCallback(exists)

    const first = await jwt({ token: { id: ID } })
    expect(first).toMatchObject({ id: ID, accountCheckedAt: expect.any(Number) })
    await jwt({ token: first! })

    expect(exists).toHaveBeenCalledTimes(1)
  })
})
