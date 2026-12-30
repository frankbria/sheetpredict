"""Count the subscriptions by tier and status, before and after a reconciliation.

Production's daily reconciliation runs with `--apply` (`production-jobs.yml`, through
`scripts/deploy/prod-deploy-sheetpredict`), which runs this before and after it, so a
wrong rewrite shows as a change in these counts:

    python -m app.billing.subscription_counts before|after

Counts only, as stored (`plan_tier`, `status`), no ids: the output lands in a public
issue. Exit 2 when a setting is missing, 3 (the exception class on stdout) when the
database could not be read.
"""

import asyncio
import os
import sys
from typing import Any

from motor.motor_asyncio import AsyncIOMotorClient

LABELS = ("before", "after")
READ_SECONDS = 30


async def counts(collection: Any) -> list[tuple[str, str, int]]:
    """(tier, status, count) for every pair present, sorted by tier then status."""
    pipeline = [
        {
            "$group": {
                "_id": {"tier": "$plan_tier", "status": "$status"},
                "n": {"$sum": 1},
            }
        }
    ]
    rows = [
        (str(row["_id"].get("tier")), str(row["_id"].get("status")), row["n"])
        async for row in collection.aggregate(pipeline)
    ]
    return sorted(rows)


def report(label: str, rows: list[tuple[str, str, int]]) -> str:
    lines = [f"subscriptions by tier and status ({label}):"]
    lines += [f"  {tier}/{status}: {n}" for tier, status, n in rows]
    lines.append(f"  total: {sum(n for _, _, n in rows)}")
    return "\n".join(lines)


async def main(argv: list[str]) -> int:
    if len(argv) != 1 or argv[0] not in LABELS:
        print("usage: python -m app.billing.subscription_counts before|after")
        return 2
    uri, db_name = os.getenv("MONGODB_URI"), os.getenv("MONGODB_DB")
    if not uri or not db_name:
        missing = [
            name
            for name, value in (("MONGODB_URI", uri), ("MONGODB_DB", db_name))
            if not value
        ]
        print(f"missing settings: {', '.join(missing)}")
        return 2
    try:
        client: AsyncIOMotorClient[dict[str, Any]] = AsyncIOMotorClient(uri)
        try:
            async with asyncio.timeout(READ_SECONDS):
                rows = await counts(client[db_name]["subscriptions"])
        finally:
            client.close()
    except Exception as exc:  # noqa: BLE001 - by class only: pymongo's text names the hosts
        print(f"could not count the subscriptions ({argv[0]}): {type(exc).__name__}")
        return 3
    print(report(argv[0], rows))
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main(sys.argv[1:])))
