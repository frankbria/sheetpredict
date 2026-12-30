/**
 * a first sign-in must land in the app, in one click.
 *
 * Auth.js sends a newly created user to `pages.newUser` instead of the callback URL.
 * It pointed at /auth/new-user, the sign-up form, so the first sign-in showed
 * "Create an Account" inside the signed-in shell and needed a second click. Read
 * from the config the same way the route-reachability guard reads it.
 */
import fs from 'fs';
import path from 'path';

const AUTH_TS = fs.readFileSync(path.join(__dirname, '..', '..', 'auth.ts'), 'utf8');

function pagesEntry(name: string): string | undefined {
  return AUTH_TS.match(new RegExp(`${name}\\s*:\\s*['"](/[^'"]*)['"]`))?.[1];
}

describe('where a first sign-in lands', () => {
  it('is the dashboard, which starts onboarding', () => {
    expect(pagesEntry('newUser')).toBe('/dashboard');
  });

  it('is never a page under /auth/ (sign-in, sign-up or error)', () => {
    expect(pagesEntry('newUser')).not.toMatch(/^\/auth\//);
  });
});
