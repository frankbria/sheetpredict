// app/auth/signin/page.tsx
//
// One image serves every host (#831), and only some deployments offer GitHub
// and Microsoft sign-in, so whether to show their buttons is read from this server's
// settings on each request, the same way auth.ts decides to register them.
import SignInForm from './SignInForm'
import { githubSignInEnabled, microsoftSignInEnabled } from '@/lib/auth-config'

export const dynamic = 'force-dynamic'

export default function SignInPage() {
  return <SignInForm showGithub={githubSignInEnabled()} showMicrosoft={microsoftSignInEnabled()} />
}
