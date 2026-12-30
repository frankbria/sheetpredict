/**
 * Sign-up page legal notice (issue #473 AC5).
 *
 * This is the page where a person actually forms the contract, so the Terms and
 * Privacy Policy have to be reachable from it before they click through OAuth.
 */

import { render, screen } from '@testing-library/react';
import '@testing-library/jest-dom';
import { readFileSync } from 'fs';
import { join } from 'path';
import SignUpPage from '@/app/auth/new-user/page';
import { COMPANY } from '@/lib/legal/company';

jest.mock('next-auth/react', () => ({ signIn: jest.fn() }));

describe('SignUpPage', () => {
  afterEach(() => {
    jest.restoreAllMocks();
  });

  it('links the Terms and Privacy Policy from the sign-up flow', () => {
    render(<SignUpPage />);
    expect(screen.getByRole('link', { name: /terms of service/i })).toHaveAttribute(
      'href',
      '/legal/terms',
    );
    expect(screen.getByRole('link', { name: /privacy policy/i })).toHaveAttribute(
      'href',
      '/legal/privacy',
    );
  });

  it('offers every OAuth provider, Google first', () => {
    render(<SignUpPage />);
    const providers = screen.getAllByRole('button').map((button) => button.textContent);
    expect(providers).toEqual([
      expect.stringMatching(/Sign up with Google$/),
      expect.stringMatching(/Sign up with GitHub$/),
      expect.stringMatching(/Sign up with Microsoft$/),
    ]);
  });

  // Production runs Google only: its server has no GitHub pair, and a button that
  // cannot work is worse than none. The page reads the setting per request.
  it('offers Google alone where the server has no GitHub sign-in', () => {
    jest.replaceProperty(process, 'env', {
      ...process.env,
      NODE_ENV: 'production',
      GITHUB_ID: '',
      GITHUB_SECRET: '',
      MICROSOFT_CLIENT_ID: '',
      MICROSOFT_CLIENT_SECRET: '',
    });
    render(<SignUpPage />);
    const providers = screen.getAllByRole('button').map((button) => button.textContent);
    expect(providers).toEqual([expect.stringMatching(/Sign up with Google$/)]);
  });

  it('offers GitHub in production where the server has the pair', () => {
    jest.replaceProperty(process, 'env', {
      ...process.env,
      NODE_ENV: 'production',
      GITHUB_ID: 'id',
      GITHUB_SECRET: 'secret',
    });
    render(<SignUpPage />);
    expect(screen.getByRole('button', { name: /Sign up with GitHub/i })).toBeInTheDocument();
  });

  it('offers Microsoft in production where the server has the pair', () => {
    jest.replaceProperty(process, 'env', {
      ...process.env,
      NODE_ENV: 'production',
      MICROSOFT_CLIENT_ID: 'id',
      MICROSOFT_CLIENT_SECRET: 'secret',
    });
    render(<SignUpPage />);
    expect(screen.getByRole('button', { name: /Sign up with Microsoft/i })).toBeInTheDocument();
  });

  // #770 AC4: the page used to be two buttons under "Create an Account", with
  // nothing saying what the account is for.
  it('says what the product does, in the signed value line', () => {
    render(<SignUpPage />);
    expect(screen.getByText(COMPANY.valueLine)).toBeInTheDocument();
  });

  it('the value line is the one the positioning document signed', () => {
    const positioning = readFileSync(
      join(__dirname, '..', '..', '..', '..', 'docs', 'product', 'positioning.md'),
      'utf8',
    );
    expect(positioning).toContain(COMPANY.valueLine);
  });
});
