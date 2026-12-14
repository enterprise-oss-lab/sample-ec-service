"""Add 180 days of local demo orders and Outbox events; repeated runs skip existing IDs."""

import json
import random
import subprocess
import urllib.request
import uuid
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

JST = ZoneInfo("Asia/Tokyo")
ROOT = Path(__file__).resolve().parents[1]
CUSTOMER = "historical-sales-demo-v1"


def build_orders(products: list[dict], today: date, days: int = 180) -> list[dict]:
    orders = []
    for offset in range(days, 0, -1):
        day = today - timedelta(days=offset)
        rng = random.Random(f"sales-history-v1:{day}")
        count = rng.randint(2, 4) + (2 if day.weekday() >= 5 else 0)
        for index in range(count):
            first = (day.toordinal() + index) % len(products)
            others = [p for i, p in enumerate(products) if i != first]
            selected = [
                products[first],
                *rng.sample(others, rng.randint(0, min(2, len(others)))),
            ]
            hour, minute = (
                (0, 30) if index == 0 else (rng.randint(8, 22), rng.randrange(60))
            )
            orders.append(
                {
                    "id": str(
                        uuid.uuid5(
                            uuid.NAMESPACE_URL,
                            f"sample-ec/sales-history/v1/{day}/{index}",
                        )
                    ),
                    "confirmed_at": datetime.combine(
                        day, time(hour, minute), JST
                    ).isoformat(),
                    "items": [
                        {
                            "inventory_id": product["id"],
                            "quantity": rng.randint(1, 3),
                            "unit_price_at_order": product["price"],
                        }
                        for product in selected
                    ],
                }
            )
    return orders


# Run in the existing Order container: use its DB driver and domain event contract.
WORKER = '''
import asyncio
import json
import os
import uuid
from datetime import datetime, timedelta, timezone
import asyncpg
from internal.domain.order import OrderConfirmedEvent, OrderItem

async def seed(orders, customer):
    conn = await asyncpg.connect(os.environ["DATABASE_URL"])
    added = 0
    try:
        async with conn.transaction():
            for spec in orders:
                order_id = uuid.UUID(spec["id"])
                confirmed_at = datetime.fromisoformat(spec["confirmed_at"]).astimezone(timezone.utc)
                inserted = await conn.fetchval(
                    """INSERT INTO orders (id, customer_id, status, correlation_id, created_at, updated_at)
                       VALUES ($1, $2, 'confirmed', $3, $4, $5)
                       ON CONFLICT (id) DO NOTHING RETURNING id""",
                    order_id, customer, str(order_id), confirmed_at - timedelta(minutes=5), confirmed_at,
                )
                if inserted is None:
                    continue
                items = []
                for row in spec["items"]:
                    item = OrderItem(**row)
                    item.id = await conn.fetchval(
                        """INSERT INTO order_items (order_id, inventory_id, quantity, unit_price_at_order)
                           VALUES ($1, $2, $3, $4) RETURNING id""",
                        order_id, item.inventory_id, item.quantity, item.unit_price_at_order,
                    )
                    items.append(item)
                event = OrderConfirmedEvent(str(uuid.uuid5(order_id, "order-confirmed")),
                                            confirmed_at, str(order_id), items)
                await conn.execute(
                    """INSERT INTO outbox_events (event_id, event_type, occurred_at, payload)
                       VALUES ($1, 'order_confirmed', $2, $3::jsonb)""",
                    uuid.UUID(event.event_id), confirmed_at, json.dumps(event.payload()),
                )
                added += 1
        summary = dict(await conn.fetchrow(
            """SELECT count(DISTINCT o.id) AS orders, count(*) AS lines,
                      sum(i.quantity::bigint * i.unit_price_at_order) AS sales_amount,
                      sum(i.quantity) AS sales_quantity,
                      min(o.updated_at) AS first_confirmed_at, max(o.updated_at) AS last_confirmed_at,
                      array_agg(DISTINCT i.inventory_id ORDER BY i.inventory_id) AS product_ids
               FROM orders o JOIN order_items i ON i.order_id=o.id WHERE o.customer_id=$1""", customer,
        ))
        summary["sales_amount"] = int(summary["sales_amount"] or 0)
        print(json.dumps({"inserted_orders": added, "skipped_orders": len(orders)-added,
                          "customer_id": customer, **summary}, default=str, ensure_ascii=False))
    finally:
        await conn.close()
'''


if __name__ == "__main__":
    products = []
    for product_id in range(1, 6):
        with urllib.request.urlopen(
            f"http://localhost:18081/products/{product_id}", timeout=30
        ) as response:
            product = json.load(response)
        if (
            product["id"] != product_id
            or type(product["price"]) is not int
            or product["price"] < 0
        ):
            raise ValueError(
                "Expected existing products 1–5 with nonnegative integer prices"
            )
        products.append(product)
    orders = build_orders(products, datetime.now(JST).date())
    code = (
        WORKER + "\nasyncio.run(seed(" + repr(orders) + ", " + repr(CUSTOMER) + "))\n"
    )
    subprocess.run(
        [
            "docker",
            "compose",
            "-p",
            "sample-ec-service",
            "--env-file",
            str(ROOT / ".env"),
            "-f",
            str(ROOT / "compose.yaml"),
            "-f",
            str(ROOT / "compose.analytics.yaml"),
            "exec",
            "-T",
            "order-service",
            "python",
            "-",
        ],
        input=code,
        text=True,
        check=True,
        cwd=ROOT,
    )
