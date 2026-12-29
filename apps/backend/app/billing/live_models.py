"""How many models a tenant may have deployed at once (owner's decision, 2026-12-29).

A deployed model is a live prediction endpoint: the API-key route
``POST /production/v1/models/{id}/predict`` answers only for a model that is
deployed (``MLModel.is_deployed``) and within the tenant's ``PlanLimits.live_models``.

Checked twice, so neither alone has to be exact:

* **At deploy** (``refuse_deploy_past_the_limit``): deploying one more than the plan
  allows is a 402 in the ``quota_exceeded`` shape the frontend's plan-limit dialog
  renders. Check-then-write, so two deploys at the same moment can both pass.
* **At serving** (``require_within_the_limit``): the tenant's live models are ranked
  by when they were deployed, and only the first ``live_models`` answer. That holds
  the limit after a downgrade or a racing deploy, and keeps the oldest endpoints
  working, the ones a customer's integration most likely calls. The rest answer 402
  until the tenant undeploys one or upgrades.

The in-app prediction form and batch predictions (session routes on ``/ml``) are not
endpoints and are not limited here: a tenant tries a model before deploying it.
"""

from typing import Any

from fastapi import HTTPException, status

from app.billing import metering
from app.billing.plans import UNLIMITED, limits_for, upgrade_available
from app.middleware.metrics import quota_denials
from app.models.ml_model import MLModel
from app.models.subscription import PlanTier
from app.services import product_events

METRIC = "live_models"


def _live(user_id: str) -> dict[str, Any]:
    return {"user_id": user_id, "is_deployed": True, "is_active": True}


async def live_model_count(user_id: str) -> int:
    """How many of the tenant's models are deployed now."""
    return await MLModel.get_motor_collection().count_documents(_live(user_id))


async def _refuse(
    user_id: str, tier: PlanTier, limit: int, used: int, message: str
) -> None:
    quota_denials.labels(metric=METRIC, tier=tier.value).inc()
    await product_events.record(
        user_id, product_events.QUOTA_DENIED, metric=METRIC, tier=tier.value
    )
    raise HTTPException(
        status_code=status.HTTP_402_PAYMENT_REQUIRED,
        detail={
            "error": "quota_exceeded",
            "metric": METRIC,
            "limit": limit,
            "used": used,
            "tier": tier.value,
            "resets_at": None,  # a standing ceiling: it frees up when a model is undeployed
            "message": message,
            "upgrade_available": upgrade_available(tier),
        },
    )


async def refuse_deploy_past_the_limit(user_id: str) -> None:
    """Raise 402 if deploying one more model would pass the tenant's limit.

    Call it only for a model that is not deployed yet: re-deploying a live model
    does not add an endpoint.
    """
    tier = await metering.effective_tier_for(user_id)
    limit = limits_for(tier).live_models
    if limit == UNLIMITED:
        return
    used = await live_model_count(user_id)
    if used < limit:
        return
    await _refuse(
        user_id,
        tier,
        limit,
        used,
        f"The {tier.value} plan includes {limit} live model{'s' if limit != 1 else ''}, "
        "and that many are deployed. Undeploy one or upgrade to deploy this model.",
    )


async def _deployed_before(model: MLModel) -> int:
    """How many of the tenant's live models were deployed before this one."""
    earlier = {"deployed_at": {"$lt": model.deployed_at}}
    same_moment = {
        "deployed_at": model.deployed_at,
        "model_id": {"$lt": model.model_id},
    }
    query = {**_live(model.user_id), "$or": [earlier, same_moment]}
    return await MLModel.get_motor_collection().count_documents(query)


async def require_within_the_limit(model: MLModel) -> None:
    """Raise 402 unless this deployed model is one of the tenant's first
    ``live_models`` by deploy time."""
    tier = await metering.effective_tier_for(model.user_id)
    limit = limits_for(tier).live_models
    if limit == UNLIMITED:
        return
    if await _deployed_before(model) < limit:
        return
    await _refuse(
        model.user_id,
        tier,
        limit,
        await live_model_count(model.user_id),
        f"This model is deployed, but the {tier.value} plan serves {limit} live "
        f"model{'s' if limit != 1 else ''} and this one was deployed after them. "
        "Undeploy another model or upgrade.",
    )
