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


def test_open_evaluation_uses_existing_database_and_redis_urls():
    settings = Settings(
        _env_file=None,
        open_evaluation=True,
        database_url="sqlite+aiosqlite:///./evaluation.db",
        redis_url="redis://localhost:6379/1",
    )

    assert settings.active_database_url == settings.database_url
    assert settings.active_redis_url.endswith("/1")


def test_open_evaluation_rejects_live_razorpay_credentials():
    with pytest.raises(ValidationError, match="only permits Razorpay test credentials"):
        Settings(
            _env_file=None,
            open_evaluation=True,
            razorpay_key_id="rzp_live_key",
        )


def test_production_rejects_open_evaluation():
    with pytest.raises(ValidationError, match="OPEN_EVALUATION must not be enabled"):
        Settings(
            _env_file=None,
            app_env="production",
            open_evaluation=True,
            database_url="postgresql+asyncpg://app:live-pass@db.example.com/live",
            redis_url="rediss://cache.example.com:6379/0",
            jwt_secret="jwt-signing-secret-for-production-32-bytes",
            supabase_url="https://project.supabase.co",
            cors_origins="https://evaluation.example.com",
            rate_limit_enabled=True,
            rate_limit_eval_bypass=False,
            enable_eval_hooks=False,
        )


def test_staging_open_evaluation_requires_a_non_default_hmac_secret():
    with pytest.raises(ValidationError, match="JWT_SECRET must be a non-default secret"):
        Settings(
            _env_file=None,
            app_env="staging",
            open_evaluation=True,
            **(
                PRODUCTION_SETTINGS
                | {
                    "jwt_secret": "short",
                }
            ),
        )
