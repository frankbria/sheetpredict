'use client';

/**
 * Settings landing page (#482). The sidebar links here; before this it 404'd
 * (#528). Hosts links to the settings sub-pages and the two account-level
 * actions: erase all data and keep the account (#259), and close the account
 * (#1298, `CloseAccountSection`).
 */
import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { useState } from 'react';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Button } from '@/components/ui/button';
import { CloseAccountSection } from '@/components/settings/CloseAccountSection';
import { ErasureConfirmDialog } from '@/components/settings/ErasureConfirmDialog';
import { NotificationPreferences } from '@/components/settings/NotificationPreferences';
import { erasureApi } from '@/lib/services/erasure';

export default function SettingsPage() {
  const router = useRouter();
  const [open, setOpen] = useState(false);
  // Whether the in-progress dialog has completed a clean erase. We navigate away
  // only when the user CLOSES the dialog afterwards, so the "Done. Removed…"
  // manifest summary is actually readable first (AC5) rather than being blown
  // away by an immediate router.push from onErased.
  const [erased, setErased] = useState(false);

  return (
    <div className="mx-auto max-w-3xl px-4 py-8 space-y-6">
      <h1 className="text-2xl font-semibold text-foreground">Settings</h1>

      <Card>
        <CardHeader>
          <CardTitle>Account</CardTitle>
          <CardDescription>Manage billing and API access.</CardDescription>
        </CardHeader>
        <CardContent className="flex flex-wrap gap-3">
          <Link href="/settings/billing">
            <Button variant="outline">Billing &amp; usage</Button>
          </Link>
          <Link href="/settings/api">
            <Button variant="outline">API keys</Button>
          </Link>
        </CardContent>
      </Card>

      <NotificationPreferences />

      <Card className="border-destructive/50">
        <CardHeader>
          <CardTitle className="text-destructive">Danger zone</CardTitle>
          <CardDescription>
            Permanently delete your data, or close the account. Neither can be undone.
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-6">
          <div className="space-y-2">
            <p className="text-sm text-muted-foreground">
              Delete everything you have made and keep the account and its plan.
            </p>
            <Button
              variant="destructive"
              onClick={() => {
                setErased(false);
                setOpen(true);
              }}
              data-testid="delete-account"
            >
              Erase all my data, keep my account
            </Button>
          </div>
          <CloseAccountSection />
        </CardContent>
      </Card>

      <ErasureConfirmDialog
        open={open}
        onOpenChange={(next) => {
          setOpen(next);
          // Navigate only once the user closes the dialog after a clean erase,
          // so the success summary is readable first. Their data is gone; the
          // dashboard re-fetches its lists on mount, so it renders empty.
          if (!next && erased) {
            router.push('/dashboard');
          }
        }}
        title="Erase all my data, keep my account"
        confirmWord="DELETE"
        confirmLabel="Delete everything"
        onConfirm={erasureApi.eraseCurrentUser}
        onErased={() => setErased(true)}
        body={
          <div className="space-y-2">
            <p>
              This permanently deletes <strong>all datasets, trained models, transformations,
              recipes, feature-store entries, and API keys</strong> you own. Your API keys stop
              working immediately. The cascade runs across stored files (S3) and cached data too.
            </p>
            <p>
              <strong>Retained:</strong> your billing records (subscription and usage) are kept —
              your account stays active and is billed as normal, and the authoritative record lives
              with our payment processor. Your notification setting above is kept too. This deletes
              your data, not the account itself: to close the account, use Close my account.
            </p>
          </div>
        }
      />
    </div>
  );
}
