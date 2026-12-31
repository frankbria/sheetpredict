// app/auth/error/page.tsx
'use client';

import { publicEnv } from '@/lib/runtimeEnv'
import { useSearchParams } from 'next/navigation';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import Link from 'next/link';
import { HugeiconsIcon } from '@/components/ui/icon';
import { AlertCircleIcon, Rocket01Icon } from '@hugeicons/core-free-icons';
import { COMPANY } from '@/lib/legal/company';
import { ACCOUNT_NOT_LINKED_MESSAGE } from '@/lib/auth-messages';

// Where a visitor who isn't on the invite list asks to hear when sign-up opens.
// Configurable per deploy; falls back to the company support mailbox so the path
// always works (issues #261, #770).
const NOTIFY_URL =
  publicEnv('NEXT_PUBLIC_INVITE_REQUEST_URL') ??
  `mailto:${COMPANY.supportEmail}?subject=${encodeURIComponent(`Tell me when ${COMPANY.serviceName} opens`)}`;

const ERROR_MESSAGES: Record<string, string> = {
  Configuration: 'There is a problem with the server configuration.',
  AccessDenied:
    `${COMPANY.serviceName} isn't open for new accounts yet. We're letting people in from an invite list for now, and we'll open to everyone soon.`,
  Verification: 'The verification token has expired or has already been used.',
  OAuthSignin: 'Error in constructing an authorization URL.',
  OAuthCallback: 'Error in handling the response from OAuth provider.',
  OAuthCreateAccount: 'Could not create OAuth provider user in the database.',
  EmailCreateAccount: 'Could not create email provider user in the database.',
  Callback: 'Error in the OAuth callback handler route.',
  OAuthAccountNotLinked: ACCOUNT_NOT_LINKED_MESSAGE,
  EmailSignin: 'Check if there is an issue with the email provider.',
  CredentialsSignin: 'Sign in failed. Check the details you provided are correct.',
  SessionRequired: 'Please sign in to access this page.',
  Default: 'An unexpected error occurred.',
};

/** `error` is caller-controlled, and `ERROR_MESSAGES['__proto__']` is not a miss. */
function authErrorMessage(error: string | null): string {
  const key = error && Object.hasOwn(ERROR_MESSAGES, error) ? error : 'Default';
  return ERROR_MESSAGES[key];
}

// A visitor refused by the invite list is not an error: they arrived early. Their
// view is calm and offers to tell them when sign-up opens (no red, no "denied").
// Lookups, not JSX branches, choose between the two views.
const VIEWS = {
  openingSoon: {
    title: 'Opening soon',
    icon: Rocket01Icon,
    iconClass: 'bg-primary/10 text-primary',
    messageClass: '',
    notify: (
      <>
        <Button asChild className="w-full">
          <a href={NOTIFY_URL}>Get notified when we open</a>
        </Button>
        <p className="text-center text-sm text-muted-foreground">
          Already invited? Sign in with the address your invite went to.
        </p>
      </>
    ),
    backVariant: 'outline',
  },
  error: {
    title: 'Authentication Error',
    icon: AlertCircleIcon,
    iconClass: 'bg-destructive/10 text-destructive',
    messageClass: 'text-destructive',
    notify: null,
    backVariant: 'default',
  },
} as const;

export default function AuthErrorPage() {
  const searchParams = useSearchParams();
  const error = searchParams.get('error');
  const view = VIEWS[error === 'AccessDenied' ? 'openingSoon' : 'error'];

  return (
    <div className="min-h-screen flex items-center justify-center bg-muted">
      <Card className="w-full max-w-md">
        <CardHeader className="text-center">
          <div className={`mx-auto mb-4 w-12 h-12 rounded-full flex items-center justify-center ${view.iconClass}`}>
            <HugeiconsIcon icon={view.icon} className="w-6 h-6" />
          </div>
          <CardTitle className="text-2xl font-bold">{view.title}</CardTitle>
          <CardDescription className={view.messageClass}>{authErrorMessage(error)}</CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          {/* asChild renders a single <a>/<Link> styled as a button — nesting a
              real <button> inside an anchor is invalid HTML and breaks a11y. */}
          {view.notify}
          <Button asChild variant={view.backVariant} className="w-full">
            <Link href="/auth/signin">Back to Sign In</Link>
          </Button>
        </CardContent>
      </Card>
    </div>
  );
}
