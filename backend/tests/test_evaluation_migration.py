from datetime import datetime, timezone

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text

from app.core.config import settings


def test_open_evaluation_migration_preserves_existing_data(tmp_path, monkeypatch):
    database_path = tmp_path / "existing-evaluation.db"
    monkeypatch.setattr(settings, "open_evaluation", False)
    monkeypatch.setattr(
        settings, "database_url", f"sqlite+aiosqlite:///{database_path}"
    )
    alembic_config = Config("alembic.ini")
    command.upgrade(alembic_config, "0004_demo_mode")

    sync_engine = create_engine(f"sqlite:///{database_path}")
    now = datetime.now(timezone.utc).isoformat()
    with sync_engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO restaurants (id, name, lat, lng, is_active) "
                "VALUES ('restaurant-1', 'Test Kitchen', 1, 2, true)"
            )
        )
        connection.execute(
            text(
                "INSERT INTO demo_users (id, display_name, is_active, created_at, last_seen_at) "
                "VALUES ('participant-1', 'Participant', true, :now, :now)"
            ),
            {"now": now},
        )
        connection.execute(
            text(
                "INSERT INTO orders (id, customer_id, restaurant_id, status, "
                "payment_status, total, razorpay_order_id, razorpay_payment_id, "
                "pickup_lat, pickup_lng, dropoff_lat, dropoff_lng, created_at, "
                "updated_at, is_demo) VALUES ('order-1', 'customer-1', "
                "'restaurant-1', 'PLACED', 'PAID', 100, 'demo_order-1', "
                "'demo_payment_order-1', 1, 2, 3, 4, :now, :now, true)"
            ),
            {"now": now},
        )

    command.upgrade(alembic_config, "head")
    command.upgrade(alembic_config, "head")

    with sync_engine.connect() as connection:
        participant = connection.execute(
            text(
                "SELECT id, display_name, is_active FROM evaluation_participants "
                "WHERE id = 'participant-1'"
            )
        ).one()
        order = connection.execute(
            text(
                "SELECT is_evaluation, razorpay_order_id, razorpay_payment_id "
                "FROM orders WHERE id = 'order-1'"
            )
        ).one()
        old_table_exists = connection.scalar(
            text(
                "SELECT COUNT(*) FROM sqlite_master WHERE type = 'table' "
                "AND name = 'demo_users'"
            )
        )

    assert participant == ("participant-1", "Participant", True)
    assert order == (True, "evaluation_order-1", "evaluation_payment_order-1")
    assert old_table_exists == 0
    sync_engine.dispose()
