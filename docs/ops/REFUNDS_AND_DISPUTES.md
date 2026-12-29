# Refunds and disputes

How a refund is issued, and what the app does when Stripe reports a refund or a dispute (#1296). The customer-facing promise is section 6 of the Terms (`/legal/terms#refunds`): a full refund of the **first** paid charge within `COMPANY.refundWindowDays` (14) days, and cancellation at period end otherwise.

## Is the customer inside the window?

Ask the app, not the calendar:

```
GET /api/v1/admin/billing/{user_id}/refund
```

It answers from `first_paid_at`, the first settled paid charge (`app/billing/refunds.py`). A 404 means the account has no subscription row and has never paid.

## Inside the window: refund in full

1. In the Stripe dashboard, open the customer's first paid charge (Payments) and choose **Refund** for the **full amount**.
2. Nothing else. The webhook receives `charge.refunded` with the charge fully refunded, marks the subscription cancelled, and cancels it in Stripe, so the customer is not billed at renewal. `/billing/status` shows FREE within a minute.

If the account still shows Pro a few minutes later, check that the webhook endpoint is subscribed to `charge.refunded` (the list in `.env.staging.example` / `.env.production.example`), then the endpoint's delivery log in Stripe.

## Outside the window: cancel at period end

Do not refund. The customer cancels from Settings → Billing (the Stripe portal), or you set **Cancel at period end** on the subscription in the dashboard. They keep access until the period they paid for ends.

## Exceptions (the Terms allow them)

- **A goodwill credit** (a fault on our side): refund **part** of a charge. A partial refund leaves the plan on.
- **A full refund of a later charge** ends the plan the same way as the in-window refund. Refund in part if the customer should keep the plan.

## Disputes (chargebacks)

The webhook handles `charge.dispute.created` and `charge.dispute.closed`, and acts on the dispute's current state, which it reads from Stripe:

| Dispute state | What the app does |
|---|---|
| open (`needs_response`, `under_review`, and the `warning_…` inquiry states) | suspends the paid tier (`Subscription.open_disputes`); the subscription itself stays on |
| `won`, `warning_closed`, `prevented` | lifts the suspension |
| `lost` | cancels the subscription, here and in Stripe |

An opened dispute logs an ERROR naming the dispute and the tenant id, which reaches Sentry. Respond in the Stripe dashboard (Payments → Disputes) before the deadline Stripe shows, with the evidence it asks for: the sign-up date, usage, and the Terms the customer accepted.

The daily subscription reconciliation repairs status, period end and tier, and never touches `open_disputes`, so it cannot lift a suspension.

## If Stripe Managed Payments is adopted

Check which of these events Stripe still sends to the account, and who issues refunds, then update this page and the webhook (#771).
