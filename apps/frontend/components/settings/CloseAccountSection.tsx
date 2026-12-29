'use client';

/**
 * "Close my account" (#1298), separate from "Erase all my data, keep my account".
 *
 * Closing cancels the subscription in Stripe, erases the data and deletes the
 * sign-in records (`POST /users/me/close`). After a clean closure the person is
 * signed out when they close the dialog, so the summary is readable first; a
 * closure with residuals keeps the account and the dialog offers a retry.
 */
import { useState } from 'react';
import { signOut } from 'next-auth/react';
import { Button } from '@/components/ui/button';
import { ErasureConfirmDialog } from '@/components/settings/ErasureConfirmDialog';
import { erasureApi } from '@/lib/services/erasure';
import { COMPANY } from '@/lib/legal/company';

export function CloseAccountSection() {
  const [open, setOpen] = useState(false);
  const [closed, setClosed] = useState(false);

  function handleOpenChange(next: boolean) {
    setOpen(next);
    if (!next && closed) void signOut({ redirectTo: '/' });
  }

  return (
    <div className="space-y-2">
      <p className="text-sm text-muted-foreground">
        Close the account itself: billing stops and you are signed out.
      </p>
      <Button
        variant="destructive"
        onClick={() => {
          setClosed(false);
          setOpen(true);
        }}
        data-testid="close-account"
      >
        Close my account
      </Button>
      <ErasureConfirmDialog
        open={open}
        onOpenChange={handleOpenChange}
        title="Close my account"
        confirmWord="CLOSE"
        confirmLabel="Close my account"
        onConfirm={erasureApi.closeAccount}
        onErased={() => setClosed(true)}
        body={
          <div className="space-y-2">
            <p>
              <strong>Your subscription is cancelled now</strong>, so you are not charged again. The
              rest of the period you have paid for is not refunded, unless you are within{' '}
              {COMPANY.refundWindowDays} days of your first paid charge: then email{' '}
              <a href={`mailto:${COMPANY.supportEmail}`}>{COMPANY.supportEmail}</a> for a refund.
            </p>
            <p>
              <strong>Deleted:</strong> all your datasets, models, transformations, recipes and API
              keys, your usage counts and settings, and your sign-in record. Signing in again later
              starts a new, empty account.
            </p>
            <p>
              <strong>Kept:</strong> the record of your subscription and its invoices, which the law
              requires us to keep. Our payment processor holds the invoices.
            </p>
          </div>
        }
      />
    </div>
  );
}
