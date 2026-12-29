"""How many models a plan may have deployed at once (owner's decision, 2026-12-29).

Free 1, Academic 2, Pro 3, Team 5, Enterprise by arrangement. Deploying past the limit
is a 402 in the `quota_exceeded` shape the plan-limit dialog renders, as
`live_models`; undeploying frees a place; the API-key serving route answers only for
a deployed model, and only for the tenant's first `live_models` by deploy time, so a
downgrade or a racing deploy cannot get past the limit.
"""

from datetime import UTC, datetime, timedelta

import pytest
from fastapi import HTTPException

from app.api.routes.production import hash_api_key
from app.billing import live_models
from app.billing.plans import PLAN_LIMITS, UNLIMITED
from app.models.api_key import APIKey
from app.models.ml_model import MLModel
from app.models.subscription import PlanTier, Subscription, SubscriptionStatus
from app.services.model_storage import ModelStorageService

TEST_USER = "test_user_123"  # async_authorized_client's user
T0 = datetime(2026, 12, 1, tzinfo=UTC)


def _model(model_id: str, *, user_id: str = TEST_USER, deployed_at: datetime | None = None,
           is_active: bool = True) -> MLModel:
    return MLModel(
        user_id=user_id,
        dataset_id="ds-live",
        model_id=model_id,
        name=model_id,
        problem_type="binary_classification",
        algorithm="Random Forest",
        target_column="target",
        feature_names=["f1", "f2"],
        cv_score=0.8,
        test_score=0.8,
        training_time=1.0,
        model_size=10,
        n_samples_train=100,
        n_features=2,
        model_path="s3://bucket/model.pkl",
        is_active=is_active,
        is_deployed=deployed_at is not None,
        deployed_at=deployed_at,
    )


async def _on(tier: PlanTier) -> None:
    await Subscription(user_id=TEST_USER, plan_tier=tier, status=SubscriptionStatus.ACTIVE).insert()


def test_the_limits_are_the_owners():
    expected = {
        PlanTier.FREE: 1,
        PlanTier.ACADEMIC: 2,
        PlanTier.PRO: 3,
        PlanTier.TEAM: 5,
        PlanTier.ENTERPRISE: UNLIMITED,
    }
    assert {tier: PLAN_LIMITS[tier].live_models for tier in PlanTier} == expected


class TestDeploy:
    async def test_a_free_tenant_deploys_one_model(self, async_authorized_client, setup_database):
        await _model("first").insert()
        resp = await async_authorized_client.put("/api/v1/ml/first/deploy", json={})
        assert resp.status_code == 200
        assert await live_models.live_model_count(TEST_USER) == 1

    async def test_deploying_past_the_limit_is_a_402_in_the_quota_shape(
        self, async_authorized_client, setup_database
    ):
        await _model("live", deployed_at=T0).insert()
        await _model("second").insert()

        resp = await async_authorized_client.put("/api/v1/ml/second/deploy", json={})

        assert resp.status_code == 402
        detail = resp.json()["detail"]
        assert detail["error"] == "quota_exceeded"
        assert detail["metric"] == "live_models"
        assert (detail["limit"], detail["used"], detail["tier"]) == (1, 1, "free")
        assert detail["resets_at"] is None
        assert detail["upgrade_available"] is True
        assert "Undeploy one or upgrade" in detail["message"]
        second = await MLModel.find_one(MLModel.model_id == "second")
        assert second.is_deployed is False

    async def test_redeploying_a_live_model_is_not_refused_and_keeps_its_place(
        self, async_authorized_client, setup_database
    ):
        await _model("live", deployed_at=T0).insert()
        resp = await async_authorized_client.put("/api/v1/ml/live/deploy", json={})
        assert resp.status_code == 200
        live = await MLModel.find_one(MLModel.model_id == "live")
        assert live.deployed_at.replace(tzinfo=UTC) == T0

    async def test_inactive_and_other_tenants_models_do_not_count(
        self, async_authorized_client, setup_database
    ):
        await _model("retired", deployed_at=T0, is_active=False).insert()
        await _model("theirs", user_id="someone_else", deployed_at=T0).insert()
        await _model("mine").insert()
        resp = await async_authorized_client.put("/api/v1/ml/mine/deploy", json={})
        assert resp.status_code == 200

    async def test_pro_deploys_three_and_is_refused_the_fourth(
        self, async_authorized_client, setup_database
    ):
        await _on(PlanTier.PRO)
        for n in range(4):
            await _model(f"m{n}").insert()
        statuses = [
            (await async_authorized_client.put(f"/api/v1/ml/m{n}/deploy", json={})).status_code
            for n in range(4)
        ]
        assert statuses == [200, 200, 200, 402]

    async def test_enterprise_has_no_limit(self, async_authorized_client, setup_database):
        await _on(PlanTier.ENTERPRISE)
        for n in range(7):
            await _model(f"e{n}", deployed_at=T0 + timedelta(minutes=n)).insert()
        await _model("one-more").insert()
        resp = await async_authorized_client.put("/api/v1/ml/one-more/deploy", json={})
        assert resp.status_code == 200


class TestUndeploy:
    async def test_undeploying_frees_the_place(self, async_authorized_client, setup_database):
        await _model("live", deployed_at=T0).insert()
        await _model("next").insert()

        resp = await async_authorized_client.delete("/api/v1/ml/live/deploy")

        assert resp.status_code == 200
        assert resp.json()["status"] == "undeployed"
        live = await MLModel.find_one(MLModel.model_id == "live")
        assert (live.is_deployed, live.deployment_endpoint, live.deployed_at) == (False, None, None)
        assert live.is_active is True  # the model itself is kept
        resp = await async_authorized_client.put("/api/v1/ml/next/deploy", json={})
        assert resp.status_code == 200

    async def test_undeploying_twice_is_fine(self, async_authorized_client, setup_database):
        await _model("idle").insert()
        assert (await async_authorized_client.delete("/api/v1/ml/idle/deploy")).status_code == 200

    async def test_another_tenants_model_is_404(self, async_authorized_client, setup_database):
        await _model("theirs", user_id="someone_else", deployed_at=T0).insert()
        resp = await async_authorized_client.delete("/api/v1/ml/theirs/deploy")
        assert resp.status_code == 404
        theirs = await MLModel.find_one(MLModel.model_id == "theirs")
        assert theirs.is_deployed is True


class TestServing:
    RAW_KEY = "sk_live_live_models_key_00000001"

    async def _key(self) -> None:
        await APIKey(
            key_id="key_live_models",
            key_hash=hash_api_key(self.RAW_KEY),
            name="limit",
            user_id=TEST_USER,
            rate_limit=1000,
            is_active=True,
            model_ids=[],
        ).insert()

    async def _predict(self, client, model_id: str):
        return await client.post(
            f"/api/v1/production/v1/models/{model_id}/predict",
            json={"data": [{"f1": 1, "f2": 2}]},
            headers={"X-API-Key": self.RAW_KEY},
        )

    async def test_a_model_that_is_not_deployed_is_not_served(
        self, async_authorized_client, setup_database
    ):
        await self._key()
        await _model("trained-only").insert()
        resp = await self._predict(async_authorized_client, "trained-only")
        assert resp.status_code == 404
        assert resp.json()["detail"] == "Model not found, inactive or not deployed"
        info = await async_authorized_client.get(
            "/api/v1/production/v1/models/trained-only/info", headers={"X-API-Key": self.RAW_KEY}
        )
        assert info.status_code == 404

    async def test_after_a_downgrade_only_the_first_deployed_are_served(
        self, async_authorized_client, setup_database, monkeypatch
    ):
        """Three deployed on Pro, now on Free: the oldest still answers, the others 402."""
        await self._key()
        for n in range(3):
            await _model(f"d{n}", deployed_at=T0 + timedelta(minutes=n)).insert()

        later = await self._predict(async_authorized_client, "d2")

        assert later.status_code == 402
        detail = later.json()["detail"]
        assert (detail["metric"], detail["limit"], detail["used"]) == ("live_models", 1, 3)
        assert "deployed after them" in detail["message"]
        # The first one passes the limit and reaches the artifact load, which has
        # nothing to load here: the route's own 503.
        async def no_artifact(*_args, **_kwargs):
            raise ValueError("no artifact in this test")

        monkeypatch.setattr(ModelStorageService, "load_model", no_artifact)
        first = await self._predict(async_authorized_client, "d0")
        assert first.status_code == 503

    async def test_two_deployed_at_the_same_moment_rank_by_model_id(self, setup_database):
        await _model("b", deployed_at=T0).insert()
        await _model("a", deployed_at=T0).insert()
        await live_models.require_within_the_limit(await MLModel.find_one(MLModel.model_id == "a"))
        with pytest.raises(HTTPException) as refused:
            await live_models.require_within_the_limit(await MLModel.find_one(MLModel.model_id == "b"))
        assert refused.value.status_code == 402

    async def test_within_a_larger_plan_every_deployed_model_is_served(self, setup_database):
        await _on(PlanTier.TEAM)
        for n in range(5):
            await _model(f"t{n}", deployed_at=T0 + timedelta(minutes=n)).insert()
        for n in range(5):
            await live_models.require_within_the_limit(
                await MLModel.find_one(MLModel.model_id == f"t{n}")
            )

    async def test_enterprise_serves_every_deployed_model(self, setup_database):
        await _on(PlanTier.ENTERPRISE)
        for n in range(8):
            await _model(f"x{n}", deployed_at=T0 + timedelta(minutes=n)).insert()
        await live_models.require_within_the_limit(await MLModel.find_one(MLModel.model_id == "x7"))
