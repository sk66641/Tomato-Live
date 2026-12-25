import asyncio
import os
from datetime import timedelta
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.db.models import (
    Base,
    DispatchOffer,
    Order,
    OrderEvent,
    Restaurant,
    Rider,
    SupportClassification,
    utcnow,
)
from app.services.dispatch_worker import accept_offer

POSTGRES_TEST_DATABASE_URL = os.getenv("POSTGRES_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(
    not POSTGRES_TEST_DATABASE_URL,
    reason="Set POSTGRES_TEST_DATABASE_URL to run row-lock race tests",
)


class RedisStub:
    async def sadd(self, *_):
        return 1

    async def zrem(self, *_):
        return 1

    async def publish(self, *_):
        return 1

    async def rpush(self, *_):
        return 1


def _order(restaurant_id: str, suffix: str) -> Order:
    return Order(
        customer_id=f"race-customer-{suffix}",
        restaurant_id=restaurant_id,
        status="READY",
        payment_status="PAID",
        total=10,
        pickup_lat=37.7,
        pickup_lng=-122.4,
        dropoff_lat=37.8,
        dropoff_lng=-122.3,
    )


@pytest.mark.asyncio
async def test_postgres_offer_assignment_and_capacity_races():
    if not POSTGRES_TEST_DATABASE_URL:
        pytest.skip("Set POSTGRES_TEST_DATABASE_URL to run row-lock race tests")
    engine = create_async_engine(POSTGRES_TEST_DATABASE_URL, pool_size=15)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)

    marker = str(uuid4())
    order_ids: list[str] = []
    rider_ids: list[str] = []
    restaurant_id = None
    try:
        async with factory() as session:
            restaurant = Restaurant(name="Race test", lat=37.7, lng=-122.4)
            session.add(restaurant)
            await session.flush()
            riders = [Rider(capacity=1) for _ in range(11)]
            orders = [_order(restaurant.id, f"{marker}-{index}") for index in range(3)]
            session.add_all(riders)
            session.add_all(orders)
            await session.flush()
            offers = [
                DispatchOffer(
                    order_id=orders[0].id,
                    rider_id=rider.id,
                    status="PENDING",
                    expires_at=utcnow() + timedelta(seconds=30),
                )
                for rider in riders[:10]
            ]
            offers.extend(
                [
                    DispatchOffer(
                        order_id=orders[1].id,
                        rider_id=riders[10].id,
                        status="PENDING",
                        expires_at=utcnow() + timedelta(seconds=30),
                    ),
                    DispatchOffer(
                        order_id=orders[2].id,
                        rider_id=riders[10].id,
                        status="PENDING",
                        expires_at=utcnow() + timedelta(seconds=30),
                    ),
                ]
            )
            session.add_all(offers)
            await session.commit()
            order_ids = [order.id for order in orders]
            rider_ids = [rider.id for rider in riders]
            restaurant_id = restaurant.id
            first_order_offer_ids = [offer.id for offer in offers[:10]]
            capacity_offer_ids = [offer.id for offer in offers[10:]]

        one_order_race = await asyncio.gather(
            *(
                accept_offer(factory, RedisStub(), rider_id, offer_id)
                for rider_id, offer_id in zip(
                    rider_ids[:10], first_order_offer_ids, strict=True
                )
            ),
            return_exceptions=True,
        )
        assert sum(not isinstance(result, BaseException) for result in one_order_race) == 1
        assert all(
            not isinstance(result, BaseException)
            or isinstance(result, HTTPException) and result.status_code == 409
            for result in one_order_race
        )

        capacity_race = await asyncio.gather(
            *(
                accept_offer(factory, RedisStub(), rider_ids[10], offer_id)
                for offer_id in capacity_offer_ids
            ),
            return_exceptions=True,
        )
        assert sum(not isinstance(result, BaseException) for result in capacity_race) == 1
        capacity_errors = [
            result for result in capacity_race if isinstance(result, HTTPException)
        ]
        assert len(capacity_errors) == 1
        assert capacity_errors[0].error_code == "RIDER_AT_CAPACITY"

        async with factory() as session:
            assert await session.scalar(
                select(func.count())
                .select_from(DispatchOffer)
                .where(
                    DispatchOffer.order_id == order_ids[0],
                    DispatchOffer.status == "ACCEPTED",
                )
            ) == 1
            rider = await session.get(Rider, rider_ids[10])
            assert rider.active_order_count == rider.capacity == 1
    finally:
        if order_ids:
            async with factory() as session:
                await session.execute(
                    delete(DispatchOffer).where(DispatchOffer.order_id.in_(order_ids))
                )
                await session.execute(
                    delete(OrderEvent).where(OrderEvent.order_id.in_(order_ids))
                )
                await session.execute(
                    delete(SupportClassification).where(
                        SupportClassification.order_id.in_(order_ids)
                    )
                )
                await session.execute(delete(Order).where(Order.id.in_(order_ids)))
                await session.execute(delete(Rider).where(Rider.id.in_(rider_ids)))
                await session.execute(delete(Restaurant).where(Restaurant.id == restaurant_id))
                await session.commit()
        await engine.dispose()
