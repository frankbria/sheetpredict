// app/auth/new-user/page.tsx
//
// One image serves every host (#831), and only some deployments offer GitHub sign-in
// (production runs Google only), so whether to show its button is read from this
// server's settings on each request, the same way auth.ts decides to register it.
import SignUpForm from './SignUpForm'
import { githubSignInEnabled } from '@/lib/auth-config'

export const dynamic = 'force-dynamic'

export default function SignUpPage() {
  return <SignUpForm showGithub={githubSignInEnabled()} />
}
