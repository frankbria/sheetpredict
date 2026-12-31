// What a person sees when Auth.js refuses a sign-in for an address that already has
// an account through another provider (OAuthAccountNotLinked). auth.ts never links
// accounts by email, so this is the answer to "I signed in with Google before and
// now tried Microsoft". Wording approved by the owner's advisor (31 Dec 2026).
import { COMPANY } from '@/lib/legal/company';

export const ACCOUNT_NOT_LINKED_MESSAGE =
  `This email already has a ${COMPANY.serviceName} account. Sign in the way you did before (for example, with Google).`;
