"""Academic is sold only to an account with a provider-verified university address.

The address is the one the sign-in provider vouched for (`verified_email` on the
NextAuth `users` row, written by `apps/frontend/lib/verified-email.ts`), never the
address the account merely carries, and only where the deployment has opened the plan.
"""

import pytest
from bson import ObjectId

from app.api.routes.billing import ACADEMIC_NEEDS_UNIVERSITY, ACADEMIC_NOT_OPEN
from app.auth.nextauth_auth import get_current_user_id
from app.billing import stripe_client
from app.billing.academic import listed_university_domains, university_domain
from app.config import settings
from app.main import app
from app.models.subscription import Subscription

CHECKOUT = "/api/v1/billing/checkout"
STATUS = "/api/v1/billing/status"
BODY = {
    "tier": "academic",
    "success_url": "http://localhost:3000/ok",
    "cancel_url": "http://localhost:3000/no",
}


@pytest.mark.parametrize(
    ("address", "domain"),
    [
        ("ada@mit.edu", "mit.edu"),
        ("ada@cs.stanford.edu", "cs.stanford.edu"),
        ("ada@ox.ac.uk", "ox.ac.uk"),
        ("Ada@Student.Unimelb.EDU.AU", "student.unimelb.edu.au"),
        ("ada@u-tokyo.ac.jp", "u-tokyo.ac.jp"),
        ("ada@ethz.ch", "ethz.ch"),
        ("ada@student.ethz.ch", "student.ethz.ch"),
        ("ada@TUM.de", "tum.de"),
        ("ada@utoronto.ca", "utoronto.ca"),
        ("ada@ethz.ch.example.com", None),
        ("ada@notethz.ch", None),
        ("ada@ch", None),
        ("ada@gmail.com", None),
        ("ada@ac.uk", None),
        ("ada@edu.au", None),
        ("ada@ac.company", None),
        ("ada@example.edu.com", None),
        ("ada@edu", None),
        ("not-an-address", None),
        ("two@at@mit.edu", None),
        ("ada@mit..edu", None),
        ("", None),
        (None, None),
    ],
)
def test_university_domain(address, domain):
    assert university_domain(address) == domain


def test_the_domain_list_holds_no_shared_suffix():
    """A listed `com.xx` or `ac.xx` would admit every address under it."""
    listed = listed_university_domains()
    shared = {"ac", "co", "com", "edu", "gov", "net", "org", "sch"}
    assert len(listed) > 10_000
    assert not [
        d for d in listed if len(d.split(".")) == 2 and d.split(".")[0] in shared
    ]
    assert not [d for d in listed if "." not in d or d != d.strip().lower()]
    free_mail = {
        "gmail.com",
        "googlemail.com",
        "outlook.com",
        "hotmail.com",
        "live.com",
        "yahoo.com",
        "icloud.com",
        "aol.com",
        "proton.me",
        "protonmail.com",
        "gmx.de",
        "web.de",
        "mail.ru",
        "yandex.ru",
        "qq.com",
        "163.com",
    }
    assert not listed & free_mail


@pytest.fixture
def _stripe_on(monkeypatch):
    monkeypatch.setattr(settings, "STRIPE_SECRET_KEY", "sk_test_x", raising=False)
    monkeypatch.setattr(settings, "STRIPE_PRICE_ACADEMIC", "price_acad", raising=False)
    monkeypatch.setenv("BACKEND_CORS_ORIGINS", "http://localhost:3000")


@pytest.fixture
def captured(monkeypatch) -> dict:
    """Stand in for Stripe's Session.create and keep what it was called with."""
    calls: dict = {}

    def _fake_create(**kwargs):
        calls.update(kwargs)
        return {"id": "cs_1", "url": "https://checkout.stripe.test/cs_1"}

    session = type("Sess", (), {"create": staticmethod(_fake_create)})
    monkeypatch.setattr(
        stripe_client,
        "_client",
        lambda: type("S", (), {"checkout": type("C", (), {"Session": session})}),
    )
    return calls


@pytest.fixture
async def account(async_authorized_client, setup_database):
    """A real NextAuth `users` row, signed in as. Returns a setter for its fields."""
    user_id = ObjectId()
    users = Subscription.get_motor_collection().database["users"]
    app.dependency_overrides[get_current_user_id] = lambda: str(user_id)

    async def _with(**fields):
        await users.insert_one({"_id": user_id, **fields})

    yield _with
    await users.delete_one({"_id": user_id})


@pytest.mark.asyncio
@pytest.mark.usefixtures("_stripe_on")
class TestAcademicCheckout:
    async def test_closed_deployment_refuses_even_a_university_account(
        self, async_authorized_client, account, captured, monkeypatch
    ):
        monkeypatch.setattr(settings, "ACADEMIC_CHECKOUT_ENABLED", False)
        await account(email="ada@ox.ac.uk", verified_email="ada@ox.ac.uk")

        response = await async_authorized_client.post(CHECKOUT, json=BODY)

        assert response.status_code == 403
        assert response.json()["detail"] == ACADEMIC_NOT_OPEN
        assert captured == {}

    @pytest.mark.parametrize(
        "fields",
        [
            {},
            {"email": "ada@ox.ac.uk"},  # carried, never verified by a provider
            {"email": "ada@gmail.com", "verified_email": "ada@gmail.com"},
        ],
        ids=["no-address", "unverified-university", "verified-non-university"],
    )
    async def test_open_deployment_refuses_without_a_verified_university_address(
        self, async_authorized_client, account, captured, monkeypatch, fields
    ):
        monkeypatch.setattr(settings, "ACADEMIC_CHECKOUT_ENABLED", True)
        await account(**fields)

        response = await async_authorized_client.post(CHECKOUT, json=BODY)

        assert response.status_code == 403
        assert response.json()["detail"] == ACADEMIC_NEEDS_UNIVERSITY
        assert captured == {}

    async def test_open_deployment_sells_to_a_verified_university_address(
        self, async_authorized_client, account, captured, monkeypatch
    ):
        monkeypatch.setattr(settings, "ACADEMIC_CHECKOUT_ENABLED", True)
        await account(email="ada@ox.ac.uk", verified_email="ada@ox.ac.uk")

        response = await async_authorized_client.post(CHECKOUT, json=BODY)

        assert response.status_code == 200
        assert captured["line_items"] == [{"price": "price_acad", "quantity": 1}]

    async def test_an_identity_with_no_account_row_is_refused(
        self, async_authorized_client, setup_database, captured, monkeypatch
    ):
        """The test identity is not an ObjectId and has no `users` row."""
        monkeypatch.setattr(settings, "ACADEMIC_CHECKOUT_ENABLED", True)

        response = await async_authorized_client.post(CHECKOUT, json=BODY)

        assert response.status_code == 403
        assert captured == {}


@pytest.mark.asyncio
class TestStatusReportsAcademic:
    @pytest.fixture(autouse=True)
    def _priced(self, monkeypatch):
        monkeypatch.setattr(
            settings, "STRIPE_PRICE_ACADEMIC", "price_acad", raising=False
        )

    async def test_open_and_eligible(
        self, async_authorized_client, account, monkeypatch
    ):
        monkeypatch.setattr(settings, "ACADEMIC_CHECKOUT_ENABLED", True)
        await account(verified_email="ada@mit.edu")

        body = (await async_authorized_client.get(STATUS)).json()

        assert body["academic_open"] is True
        assert body["academic_eligible"] is True

    async def test_closed_and_not_eligible(
        self, async_authorized_client, account, monkeypatch
    ):
        monkeypatch.setattr(settings, "ACADEMIC_CHECKOUT_ENABLED", False)
        await account(email="ada@mit.edu")

        body = (await async_authorized_client.get(STATUS)).json()

        assert body["academic_open"] is False
        assert body["academic_eligible"] is False

    async def test_switched_on_but_unpriced_is_not_open(
        self, async_authorized_client, account, monkeypatch
    ):
        """Checkout would answer 503 without a price, so the page must not offer it."""
        monkeypatch.setattr(settings, "ACADEMIC_CHECKOUT_ENABLED", True)
        monkeypatch.setattr(settings, "STRIPE_PRICE_ACADEMIC", None, raising=False)
        await account(verified_email="ada@mit.edu")

        body = (await async_authorized_client.get(STATUS)).json()

        assert body["academic_open"] is False
        assert body["academic_eligible"] is True
