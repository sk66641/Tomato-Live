import pytest
from pydantic import ValidationError

from app.core.config import Settings


PRODUCTION_SETTINGS = {
    "database_url": "postgresql+asyncpg://app:strong-password@db.example.com/app",
    "redis_url": "rediss://cache.example.com:6379/0",
    "jwt_secret": "jwt-signing-secret-for-production-32-bytes",
    "webhook_secret": "webhook-signing-secret-production-32-bytes",
    "supabase_url": "https://project.supabase.co",
    "razorpay_key_id": "rzp_live_key",
    "razorpay_key_secret": "razorpay-live-key-secret",
    "razorpay_webhook_secret": "razorpay-webhook-secret-production-32-bytes",
    "cors_origins": "https://app.example.com",
    "rate_limit_enabled": True,
    "rate_limit_eval_bypass": False,
    "enable_eval_hooks": False,
}


def test_production_configuration_accepts_secure_values():
    settings = Settings(
        _env_file=None,
        app_env="production",
        **PRODUCTION_SETTINGS,
    )

    assert settings.app_env == "production"


@pytest.mark.parametrize(
    "overrides",
    [
        {"database_url": "sqlite+aiosqlite:///./tomato.db"},
        {"database_url": "postgresql+asyncpg://app:tomato@db.example.com/app"},
        {"redis_url": "redis://localhost:6379/0"},
        {"supabase_url": None},
        {"supabase_url": "http://project.supabase.co"},
        {"supabase_jwt_audience": ""},
        {"razorpay_key_id": "rzp_test_key"},
        {"razorpay_key_secret": None},
        {"razorpay_webhook_secret": "short"},
        {"enable_eval_hooks": True},
        {"rate_limit_enabled": False},
        {"rate_limit_eval_bypass": True},
        {"cors_origins": "http://app.example.com"},
        {"cors_origins": "*"},
    ],
)
def test_production_configuration_rejects_unsafe_values(overrides):
    with pytest.raises(ValidationError, match="Invalid production configuration"):
        Settings(
            _env_file=None,
            app_env="production",
            **(PRODUCTION_SETTINGS | overrides),
        )


def test_development_configuration_keeps_local_defaults():
    settings = Settings(_env_file=None)

    assert settings.app_env == "development"
    assert settings.database_url.startswith("sqlite")


def test_staging_configuration_requires_razorpay_test_credentials():
    settings = Settings(
        _env_file=None,
        app_env="staging",
        **(PRODUCTION_SETTINGS | {"razorpay_key_id": "rzp_test_key"}),
    )

    assert settings.app_env == "staging"


def test_demo_mode_uses_dedicated_database_and_redis_overrides_when_configured():
    settings = Settings(
        _env_file=None,
        demo_mode=True,
        database_url="sqlite+aiosqlite:///./tomato.db",
        redis_url="redis://localhost:6379/0",
        demo_database_url="sqlite+aiosqlite:///./tomato-demo.db",
        demo_redis_url="redis://localhost:6379/1",
    )

    assert settings.active_database_url.endswith("tomato-demo.db")
    assert settings.active_redis_url.endswith("/1")


def test_demo_mode_reuses_primary_database_and_redis_when_overrides_are_blank():
    settings = Settings(
        _env_file=None,
        demo_mode=True,
        database_url="sqlite+aiosqlite:///./tomato-demo.db",
        redis_url="redis://localhost:6379/1",
        demo_database_url="",
        demo_redis_url="",
    )

    assert settings.active_database_url == settings.database_url
    assert settings.active_redis_url == settings.redis_url


def test_demo_mode_accepts_explicit_reuse_of_primary_urls():
    settings = Settings(
        _env_file=None,
        demo_mode=True,
        database_url="sqlite+aiosqlite:///./tomato-demo.db",
        redis_url="redis://localhost:6379/1",
        demo_database_url="sqlite+aiosqlite:///./tomato-demo.db",
        demo_redis_url="redis://localhost:6379/1",
    )

    assert settings.active_database_url == settings.database_url
    assert settings.active_redis_url == settings.redis_url


@pytest.mark.parametrize(
    "overrides",
    [
        {"demo_database_url": "sqlite+aiosqlite:///./tomato-demo.db"},
        {
            "database_url": "sqlite+aiosqlite:///./tomato.db",
            "redis_url": "redis://localhost:6379/0",
            "demo_database_url": "sqlite+aiosqlite:///./tomato.db",
            "demo_redis_url": "redis://localhost:6379/1",
        },
        {
            "database_url": "sqlite+aiosqlite:///./tomato.db",
            "redis_url": "redis://localhost:6379/0",
            "demo_database_url": "sqlite+aiosqlite:///./tomato-demo.db",
            "demo_redis_url": "redis://localhost:6379/0",
        },
        {
            "database_url": "sqlite+aiosqlite:///./tomato.db",
            "redis_url": "redis://localhost:6379/0",
            "demo_database_url": "sqlite+aiosqlite:///./tomato-demo.db",
            "demo_redis_url": "redis://localhost:6379/1",
            "razorpay_key_id": "rzp_live_key",
        },
    ],
)
def test_demo_mode_rejects_missing_or_unsafe_isolation(overrides):
    with pytest.raises(ValidationError, match="Invalid demo configuration"):
        Settings(
            _env_file=None,
            demo_mode=True,
            **overrides,
        )


def test_production_demo_mode_does_not_require_live_payment_credentials():
    settings = Settings(
        _env_file=None,
        app_env="production",
        demo_mode=True,
        database_url="postgresql+asyncpg://app:live-pass@db.example.com/live",
        redis_url="rediss://cache.example.com:6379/0",
        demo_database_url="postgresql+asyncpg://app:demo-pass@db.example.com/demo",
        demo_redis_url="rediss://cache.example.com:6379/1",
        jwt_secret="jwt-signing-secret-for-production-32-bytes",
        supabase_url="https://project.supabase.co",
        cors_origins="https://demo.example.com",
        rate_limit_enabled=True,
        rate_limit_eval_bypass=False,
        enable_eval_hooks=False,
    )

    assert settings.demo_mode is True
    assert settings.razorpay_key_id is None


def test_production_demo_mode_requires_a_non_default_hmac_secret():
    with pytest.raises(ValidationError, match="JWT_SECRET must be a non-default secret"):
        Settings(
            _env_file=None,
            app_env="production",
            demo_mode=True,
            **(
                PRODUCTION_SETTINGS
                | {
                    "jwt_secret": "short",
                    "demo_database_url": (
                        "postgresql+asyncpg://app:demo-pass@db.example.com/demo"
                    ),
                    "demo_redis_url": "rediss://cache.example.com:6379/1",
                }
            ),
        )
