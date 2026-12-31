/**
 * @jest-environment node
 *
 * A first sign-in lands in the app in one click.
 *
 * Auth.js sends a user it has just created to `pages.newUser` instead of the
 * callback URL. That was /auth/new-user, the sign-up form, so the first sign-in
 * showed "Create an Account" inside the signed-in shell and needed a second click.
 *
 * This drives Auth.js itself through a whole OAuth sign-in with the app's real
 * `AUTH_PAGES`: a stand-in provider (its token and profile endpoints answered by
 * `customFetch`) and an in-memory adapter, so the first sign-in creates a user
 * exactly as the Mongo adapter does. The redirect it checks is the one the
 * browser follows after the provider sends it back.
 *
 * The same sign-ins show that no sign-in makes a second users row for one person:
 * a returning sign-in finds the user it made, and the same address arriving from
 * a second provider is refused (OAuthAccountNotLinked) rather than added.
 */
import fs from 'fs';
import path from 'path';
import { Auth, customFetch } from '@auth/core';
import type { Adapter, AdapterAccount, AdapterUser } from '@auth/core/adapters';
import type { OAuthConfig } from '@auth/core/providers';
import { AUTH_PAGES } from '@/lib/auth-pages';

const ORIGIN = 'https://dev.example.test';
const CALLBACK_URL = `${ORIGIN}/upload`;

function memoryAdapter(): Adapter & { userCount: () => number } {
  const users = new Map<string, AdapterUser>();
  const accounts = new Map<string, string>();
  return {
    userCount: () => users.size,
    createUser: async (user) => {
      const created = { ...user, id: `user-${users.size + 1}` };
      users.set(created.id, created);
      return created;
    },
    getUser: async (id) => users.get(id) ?? null,
    getUserByEmail: async (email) => [...users.values()].find((u) => u.email === email) ?? null,
    getUserByAccount: async ({ provider, providerAccountId }) =>
      users.get(accounts.get(`${provider}:${providerAccountId}`) ?? '') ?? null,
    updateUser: async (user) => ({ ...users.get(user.id)!, ...user }),
    linkAccount: async (account: AdapterAccount) => {
      accounts.set(`${account.provider}:${account.providerAccountId}`, account.userId);
    },
  };
}

/** Answers the provider's token and profile requests, as the real provider would. */
const providerEndpoints = async (input: RequestInfo | URL): Promise<Response> => {
  const url = String(input instanceof Request ? input.url : input);
  if (url.endsWith('/token')) {
    return Response.json({ access_token: 'stand-in-access-token', token_type: 'bearer' });
  }
  if (url.endsWith('/userinfo')) {
    return Response.json({ sub: 'person-1', email: 'new.person@example.test', name: 'New Person' });
  }
  return new Response('not found', { status: 404 });
};

type Profile = { sub: string; email: string; name: string };

/** A stand-in provider; every one vouches for the same address. */
const standIn = (id: string): OAuthConfig<Profile> => ({
  id,
  name: id,
  type: 'oauth',
  clientId: 'client',
  clientSecret: 'secret',
  authorization: 'https://provider.example.test/authorize',
  token: 'https://provider.example.test/token',
  userinfo: 'https://provider.example.test/userinfo',
  checks: ['state'],
  profile: (p) => ({ id: `${id}:${p.sub}`, email: p.email, name: p.name }),
  [customFetch]: providerEndpoints,
});
const provider = standIn('stand-in');

/** Cookies a response sets, as one Cookie header (name=value pairs only). */
function cookiesFrom(response: Response, jar: Map<string, string>): string {
  for (const line of response.headers.getSetCookie()) {
    const [pair] = line.split(';');
    const at = pair.indexOf('=');
    jar.set(pair.slice(0, at), pair.slice(at + 1));
  }
  return [...jar].map(([k, v]) => `${k}=${v}`).join('; ');
}

/** One whole sign-in, from the button to the provider's return. Returns where it lands. */
async function signInOnce(adapter: Adapter, via: OAuthConfig<Profile> = provider): Promise<URL> {
  const config = {
    adapter,
    providers: [via],
    pages: AUTH_PAGES,
    session: { strategy: 'jwt' as const },
    secret: 'test-secret-at-least-thirty-two-characters',
    trustHost: true,
    basePath: '/api/auth',
  };
  const jar = new Map<string, string>();
  const csrf = await Auth(new Request(`${ORIGIN}/api/auth/csrf`), config);
  const { csrfToken } = (await csrf.json()) as { csrfToken: string };

  const start = await Auth(
    new Request(`${ORIGIN}/api/auth/signin/${via.id}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/x-www-form-urlencoded', cookie: cookiesFrom(csrf, jar) },
      body: new URLSearchParams({ csrfToken, callbackUrl: CALLBACK_URL }),
    }),
    config,
  );
  const authorize = new URL(start.headers.get('location') ?? '');
  expect(authorize.origin + authorize.pathname).toBe('https://provider.example.test/authorize');

  const back = await Auth(
    new Request(
      `${ORIGIN}/api/auth/callback/${via.id}?code=stand-in-code&state=${authorize.searchParams.get('state')}`,
      { headers: { cookie: cookiesFrom(start, jar) } },
    ),
    config,
  );
  expect(back.status).toBe(302);
  return new URL(back.headers.get('location') ?? '', ORIGIN);
}

describe('where a sign-in lands', () => {
  it('lands a brand-new user on the dashboard (which starts onboarding), in one click', async () => {
    const landed = await signInOnce(memoryAdapter());
    expect(landed.pathname).toBe('/dashboard');
  });

  it('lands a returning user on the page they were heading to', async () => {
    const adapter = memoryAdapter();
    await signInOnce(adapter);
    const landed = await signInOnce(adapter);
    expect(landed.href).toBe(CALLBACK_URL);
  });

  it('never sends a new user to a page under /auth/ (sign-in, sign-up or error)', () => {
    expect(AUTH_PAGES.newUser).not.toMatch(/^\/auth\//);
  });

  it('is the configuration auth.ts actually uses', () => {
    const src = fs.readFileSync(path.join(__dirname, '..', '..', 'auth.ts'), 'utf8');
    expect(src).toMatch(/^\s*pages:\s*AUTH_PAGES,\s*$/m);
  });
});

function sourcesUnder(dir: string): string[] {
  return fs.readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) return sourcesUnder(full);
    return /\.(ts|tsx)$/.test(entry.name) ? [full] : [];
  });
}

/** Source with its block and line comments removed (good enough for a name search). */
function withoutComments(src: string): string {
  return src.replace(/\/\*[\s\S]*?\*\//g, '').replace(/(^|[^:])\/\/.*$/gm, '$1');
}

describe('one users row per person', () => {
  it('adds no second users row when a user signs in again', async () => {
    const adapter = memoryAdapter();
    await signInOnce(adapter);
    await signInOnce(adapter);
    expect(adapter.userCount()).toBe(1);
  });

  it('refuses the same address from a second provider instead of adding a users row', async () => {
    const adapter = memoryAdapter();
    await signInOnce(adapter, standIn('first-provider'));
    const landed = await signInOnce(adapter, standIn('second-provider'));
    expect(landed.pathname).toBe(AUTH_PAGES.signIn);
    expect(landed.searchParams.get('error')).toBe('OAuthAccountNotLinked');
    expect(adapter.userCount()).toBe(1);
  });

  // Any mention outside a comment counts (a key, shorthand, a quoted key), in auth.ts
  // or any module under lib/ that could build its providers.
  it('never links accounts by email in auth.ts or lib/', () => {
    const root = path.join(__dirname, '..', '..');
    const sources = [path.join(root, 'auth.ts'), ...sourcesUnder(path.join(root, 'lib'))];
    const linking = sources.filter((file) =>
      withoutComments(fs.readFileSync(file, 'utf8')).includes('allowDangerousEmailAccountLinking'),
    );
    expect(linking).toEqual([]);
  });
});
