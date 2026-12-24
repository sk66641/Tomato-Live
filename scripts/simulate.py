"""Exercise actor setup, payment, dispatch, and moving rider heartbeats."""

import argparse
import asyncio
import hashlib
import hmac
import json
import math
import time

import httpx

from app.core.config import settings


async def run(base_url: str, duration: int, order_count: int) -> None:
    secret = settings.webhook_secret.encode()
    metrics = {
        "orders_created": 0,
        "payments_sent": 0,
        "assignments": {},
        "delivered": 0,
        "conflicts": 0,
        "double_assignments": 0,
        "capacity_violations": 0,
        "location_updates": 0,
    }
    stop_riders = asyncio.Event()
    async with httpx.AsyncClient(
        base_url=base_url,
        timeout=20,
        headers={"X-Eval-Load-Test": "true"},
    ) as client:
        actors_response = await client.post(
            "/api/eval/actors",
            json={
                "riders": 100,
                "restaurants": 5,
                "customers": order_count,
                "near": {"lat": 37.7749, "lng": -122.4194},
                "rider_capacity": 2,
            },
        )
        actors_response.raise_for_status()
        actors = actors_response.json()
        if not actors["restaurants"] or not actors["customers"]:
            raise RuntimeError("The evaluation actor endpoint returned no actors")
        active_orders = {rider["id"]: 0 for rider in actors["riders"]}

        async def move_rider(index: int, rider: dict) -> None:
            location_due = 0.0
            phase = index / 100
            while not stop_riders.is_set():
                now = time.monotonic()
                if now >= location_due:
                    lat = 37.7749 + math.sin(phase) * 0.004
                    lng = -122.4194 + math.cos(phase) * 0.004
                    response = await client.post(
                        f"/api/riders/{rider['id']}/location",
                        headers={"Authorization": f"Bearer {rider['token']}"},
                        json={"lat": lat, "lng": lng},
                    )
                    response.raise_for_status()
                    metrics["location_updates"] += 1
                    phase += 0.015
                    location_due = now + 5

                offers_response = await client.get(
                    f"/api/riders/{rider['id']}/offers",
                    headers={"Authorization": f"Bearer {rider['token']}"},
                )
                offers_response.raise_for_status()
                for offer in offers_response.json()["offers"]:
                    accepted_response = await client.post(
                        f"/api/riders/{rider['id']}/offers/{offer['offer_id']}/accept",
                        headers={"Authorization": f"Bearer {rider['token']}"},
                    )
                    if accepted_response.status_code == 409:
                        metrics["conflicts"] += 1
                        continue
                    accepted_response.raise_for_status()
                    previous = metrics["assignments"].get(offer["order_id"])
                    if previous is not None and previous != rider["id"]:
                        metrics["conflicts"] += 1
                        metrics["double_assignments"] += 1
                    metrics["assignments"][offer["order_id"]] = rider["id"]
                    active_orders[rider["id"]] += 1
                    if active_orders[rider["id"]] > rider["capacity"]:
                        metrics["capacity_violations"] += 1
                    order_headers = {"Authorization": f"Bearer {rider['token']}"}
                    for status in ("PICKED_UP", "DELIVERED"):
                        status_response = await client.post(
                            f"/api/orders/{offer['order_id']}/status",
                            headers=order_headers,
                            json={"status": status},
                        )
                        status_response.raise_for_status()
                    metrics["delivered"] += 1
                    active_orders[rider["id"]] -= 1
                await asyncio.sleep(1)

        rider_tasks = [
            asyncio.create_task(move_rider(index, rider))
            for index, rider in enumerate(actors["riders"])
        ]
        started = time.monotonic()
        interval = duration / max(order_count, 1)
        for index in range(order_count):
            customer = actors["customers"][index % len(actors["customers"])]
            restaurant = actors["restaurants"][index % len(actors["restaurants"])]
            headers = {
                "Authorization": f"Bearer {customer['token']}",
                "Idempotency-Key": f"sim-{index}",
            }
            response = await client.post(
                "/api/orders",
                headers=headers,
                json={
                    "restaurant_id": restaurant["id"],
                    "total": 24.5,
                    "pickup_lat": 37.7749,
                    "pickup_lng": -122.4194,
                    "dropoff_lat": 37.7849,
                    "dropoff_lng": -122.4094,
                },
            )
            response.raise_for_status()
            order = response.json()
            metrics["orders_created"] += 1
            raw_event = json.dumps(
                {
                    "id": f"sim-payment-{index}",
                    "type": "payment.succeeded",
                    "data": {"order_id": order["id"], "amount": order["total"]},
                },
                separators=(",", ":"),
            ).encode()
            timestamp = int(time.time())
            digest = hmac.new(
                secret,
                str(timestamp).encode() + b"." + raw_event,
                hashlib.sha256,
            ).hexdigest()
            payment = await client.post(
                "/api/payments/webhook",
                content=raw_event,
                headers={
                    "Content-Type": "application/json",
                    "X-Signature": f"t={timestamp},v1={digest}",
                },
            )
            payment.raise_for_status()
            metrics["payments_sent"] += 1
            restaurant_headers = {
                "Authorization": f"Bearer {restaurant['token']}"
            }
            for status in ("ACCEPTED", "READY"):
                status_response = await client.post(
                    f"/api/orders/{order['id']}/status",
                    headers=restaurant_headers,
                    json={"status": status},
                )
                status_response.raise_for_status()
            wait = started + (index + 1) * interval - time.monotonic()
            if wait > 0:
                await asyncio.sleep(wait)

        await asyncio.sleep(30)
        stop_riders.set()
        await asyncio.gather(*rider_tasks)

    assigned_riders = list(metrics["assignments"].values())
    zero_double_assignment = metrics["double_assignments"] == 0
    print(
        "Simulation summary: "
        f"orders={metrics['orders_created']}, "
        f"payments={metrics['payments_sent']}, "
        f"assignments={len(metrics['assignments'])}, "
        f"delivered={metrics['delivered']}, "
        f"rider_location_updates={metrics['location_updates']}, "
        f"offer_conflicts={metrics['conflicts']}, "
        f"double_assignments={metrics['double_assignments']}, "
        f"capacity_violations={metrics['capacity_violations']}, "
        f"zero_double_assignment={zero_double_assignment}, "
        f"unique_assigned_riders={len(set(assigned_riders))}"
    )
    if not zero_double_assignment or metrics["capacity_violations"]:
        raise RuntimeError("Detected an assignment or capacity invariant violation")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="http://localhost:8000")
    parser.add_argument("--duration", type=int, default=120)
    parser.add_argument("--orders", type=int, default=200)
    args = parser.parse_args()
    asyncio.run(run(args.base_url, args.duration, args.orders))


if __name__ == "__main__":
    main()
