/**
 * @jest-environment node
 */
/**
 * Academic eligibility starts at sign-in: the address Google vouched for is
 * recorded as `verified_email`, which the backend's `app/billing/academic.py` reads.
 * A typed or unverified address must never be recorded.
 */
import type { MongoClient } from 'mongodb'
import { ObjectId } from 'mongodb'
import { recordVerifiedEmail, verifiedAddress, workspaceDomain } from '@/lib/verified-email'

function fakeClient(updateOne: jest.Mock) {
  const collection = jest.fn(() => ({ updateOne }))
  const db = jest.fn(() => ({ collection }))
  return { client: { db } as unknown as MongoClient, db, collection }
}

const ID = new ObjectId().toHexString()

describe('verifiedAddress', () => {
  it.each([
    ['google', { email: 'Ada@OX.ac.uk ', email_verified: true }, 'ada@ox.ac.uk'],
    ['google', { email: 'ada@ox.ac.uk', email_verified: false }, null],
    ['google', { email: 'ada@ox.ac.uk', email_verified: 'true' }, null],
    ['google', { email: 'ada@ox.ac.uk' }, null],
    ['google', { email_verified: true }, null],
    ['google', null, null],
    ['github', { email: 'ada@ox.ac.uk', email_verified: true }, null],
    [undefined, { email: 'ada@ox.ac.uk', email_verified: true }, null],
  ])('%s %j -> %s', (provider, profile, expected) => {
    expect(verifiedAddress(provider, profile)).toBe(expected)
  })
})

describe('workspaceDomain', () => {
  it.each([
    ['google', { hd: 'OX.ac.uk ' }, 'ox.ac.uk'],
    ['google', { hd: '' }, null],
    ['google', { hd: 42 }, null],
    ['google', {}, null],
    ['github', { hd: 'ox.ac.uk' }, null],
  ])('%s %j -> %s', (provider, profile, expected) => {
    expect(workspaceDomain(provider, profile)).toBe(expected)
  })
})

describe('recordVerifiedEmail', () => {
  const previousDb = process.env.MONGODB_DB
  beforeEach(() => {
    process.env.MONGODB_DB = 'narrative'
  })
  afterAll(() => {
    process.env.MONGODB_DB = previousDb
  })

  it('sets the address Google verified on the adapter users row', async () => {
    const updateOne = jest.fn().mockResolvedValue({})
    const { client, db, collection } = fakeClient(updateOne)

    await recordVerifiedEmail(client, ID, 'google', { email: 'ada@mit.edu', email_verified: true, hd: 'mit.edu' })

    expect(db).toHaveBeenCalledWith('narrative')
    expect(collection).toHaveBeenCalledWith('users')
    const [filter, update] = updateOne.mock.calls[0]
    expect(filter._id.toHexString()).toBe(ID)
    expect(update.$set).toMatchObject({
      verified_email: 'ada@mit.edu',
      verified_email_provider: 'google',
      verified_email_workspace: 'mit.edu',
    })
    expect(update.$set.verified_email_at).toBeInstanceOf(Date)
  })

  it('records a personal Google account as having no Workspace domain', async () => {
    const updateOne = jest.fn().mockResolvedValue({})
    const { client } = fakeClient(updateOne)

    await recordVerifiedEmail(client, ID, 'google', { email: 'ada@mit.edu', email_verified: true })

    expect(updateOne.mock.calls[0][1].$set.verified_email_workspace).toBeNull()
  })

  it('clears the record when Google vouches for nothing', async () => {
    const updateOne = jest.fn().mockResolvedValue({})
    const { client } = fakeClient(updateOne)

    await recordVerifiedEmail(client, ID, 'google', { email: 'ada@mit.edu', email_verified: false })

    expect(updateOne.mock.calls[0][1]).toEqual({
      $unset: { verified_email: '', verified_email_provider: '', verified_email_workspace: '', verified_email_at: '' },
    })
  })

  it.each([
    ['another provider', ID, 'github'],
    ['an identity with no users row', 'test-user-12345', 'google'],
    ['no id', undefined, 'google'],
  ])('writes nothing for %s', async (_case, userId, provider) => {
    const updateOne = jest.fn()
    const { client } = fakeClient(updateOne)

    await recordVerifiedEmail(client, userId, provider, { email: 'ada@mit.edu', email_verified: true })

    expect(updateOne).not.toHaveBeenCalled()
  })

  it('never fails the sign-in when the database cannot be written', async () => {
    const spy = jest.spyOn(console, 'error').mockImplementation(() => {})
    const { client } = fakeClient(jest.fn().mockRejectedValue(new Error('mongo down')))

    await expect(
      recordVerifiedEmail(client, ID, 'google', { email: 'ada@mit.edu', email_verified: true }),
    ).resolves.toBeUndefined()
    expect(spy).toHaveBeenCalled()
    spy.mockRestore()
  })
})
