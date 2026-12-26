from typing import Literal, Self
from urllib.parse import urlparse

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_env: Literal["development", "staging", "production"] = "development"
    database_url: str = "sqlite+aiosqlite:///./tomato.db"
    redis_url: str = "redis://localhost:6379/0"
    demo_mode: bool = False
    demo_database_url: str | None = None
    demo_redis_url: str | None = None
    jwt_secret: str = "development-only-change-me-use-at-least-32-bytes"
    jwt_algorithm: str = "HS256"
    webhook_secret: str = "whsec_aiopen_r2_test"
    supabase_url: str | None = None
    supabase_jwt_audience: str = "authenticated"
    supabase_service_role_key: str | None = None
    razorpay_key_id: str | None = None
    razorpay_key_secret: str | None = None
    razorpay_webhook_secret: str | None = None
    openai_api_key: str | None = None
    gemini_api_key: str | None = None
    enable_eval_hooks: bool = False
    run_embedded_worker: bool = False
    rate_limit_enabled: bool = True
    rate_limit_eval_bypass: bool = False
    rate_limit_default: int = 120
    rate_limit_orders: int = 60
    rate_limit_webhook: int = 300
    rate_limit_riders: int = 180
    rate_limit_window_seconds: int = 60
    cors_origins: str = "http://localhost:5173,http://localhost:3000"
    api_host: str = "0.0.0.0"
    api_port: int = 8000

    @property
    def active_database_url(self) -> str:
        if self.demo_mode:
            return self.demo_database_url or self.database_url
        return self.database_url

    @property
    def active_redis_url(self) -> str:
        if self.demo_mode:
            return self.demo_redis_url or self.redis_url
        return self.redis_url

    @model_validator(mode="after")
    def validate_production_settings(self) -> Self:
        problems = []
        if self.demo_mode:
            if self.app_env != "development" and (
                len(self.jwt_secret.encode()) < 32
                or self.jwt_secret == "development-only-change-me-use-at-least-32-bytes"
            ):
                problems.append(
                    "JWT_SECRET must be a non-default secret of at least 32 bytes "
                    "when demo mode is enabled"
                )
            if bool(self.demo_database_url) != bool(self.demo_redis_url):
                problems.append(
                    "DEMO_DATABASE_URL and DEMO_REDIS_URL must both be set or "
                    "both be empty to reuse DATABASE_URL and REDIS_URL"
                )
            elif self.demo_database_url and self.demo_redis_url:
                live_database = urlparse(self.database_url)
                demo_database = urlparse(self.demo_database_url)
                same_database = (
                    live_database.hostname == demo_database.hostname
                    and live_database.port == demo_database.port
                    and live_database.path == demo_database.path
                )

                live_redis = urlparse(self.redis_url)
                demo_redis = urlparse(self.demo_redis_url)
                same_redis = (
                    live_redis.hostname == demo_redis.hostname
                    and live_redis.port == demo_redis.port
                    and live_redis.path == demo_redis.path
                )
                if same_database != same_redis:
                    problems.append(
                        "Demo database and Redis overrides must either both reuse "
                        "the primary URLs or both point to separate demo services"
                    )
                if self.app_env != "development" and (
                    not self.demo_database_url.startswith("postgresql+asyncpg://")
                    or not demo_database.hostname
                ):
                    problems.append(
                        "DEMO_DATABASE_URL must use postgresql+asyncpg outside development"
                    )
                if self.app_env != "development" and (
                    demo_redis.scheme not in {"redis", "rediss"}
                    or not demo_redis.hostname
                    or demo_redis.hostname in {"localhost", "127.0.0.1", "::1"}
                ):
                    problems.append(
                        "DEMO_REDIS_URL must use a remote Redis service outside development"
                    )
            if self.razorpay_key_id and not self.razorpay_key_id.startswith("rzp_test_"):
                problems.append("DEMO_MODE only permits Razorpay test credentials")

        if self.app_env == "development":
            if problems:
                raise ValueError("Invalid demo configuration: " + "; ".join(problems))
            return self

        database = urlparse(self.database_url)
        if (
            not self.database_url.startswith("postgresql+asyncpg://")
            or not database.hostname
        ):
            problems.append("DATABASE_URL must use postgresql+asyncpg")
        elif database.password == "tomato":
            problems.append("DATABASE_URL must not use the example database password")

        redis = urlparse(self.redis_url)
        if (
            redis.scheme not in {"redis", "rediss"}
            or not redis.hostname
            or redis.hostname in {"localhost", "127.0.0.1", "::1"}
        ):
            problems.append("REDIS_URL must not point to localhost")
        supabase = urlparse(self.supabase_url or "")
        if (
            supabase.scheme != "https"
            or not supabase.hostname
            or supabase.path not in {"", "/"}
            or supabase.query
            or supabase.fragment
        ):
            problems.append("SUPABASE_URL must be an HTTPS project URL")
        if not self.supabase_jwt_audience:
            problems.append("SUPABASE_JWT_AUDIENCE is required")
        if not self.demo_mode:
            key_prefix = "rzp_live_" if self.app_env == "production" else "rzp_test_"
            if not self.razorpay_key_id or not self.razorpay_key_id.startswith(key_prefix):
                problems.append(f"RAZORPAY_KEY_ID must start with {key_prefix}")
            if not self.razorpay_key_secret:
                problems.append("RAZORPAY_KEY_SECRET is required")
            if (
                not self.razorpay_webhook_secret
                or len(self.razorpay_webhook_secret.encode()) < 32
            ):
                problems.append(
                    "RAZORPAY_WEBHOOK_SECRET must be set and at least 32 bytes"
                )
        if self.enable_eval_hooks:
            problems.append("ENABLE_EVAL_HOOKS must be false")
        if not self.rate_limit_enabled:
            problems.append("RATE_LIMIT_ENABLED must be true")
        if self.rate_limit_eval_bypass:
            problems.append("RATE_LIMIT_EVAL_BYPASS must be false")

        origins = [
            origin.strip()
            for origin in self.cors_origins.split(",")
            if origin.strip()
        ]
        parsed_origins = [urlparse(origin) for origin in origins]
        if not origins or any(
            origin == "*"
            or parsed.scheme != "https"
            or not parsed.hostname
            or parsed.hostname in {"localhost", "127.0.0.1", "::1"}
            or parsed.path
            or parsed.query
            or parsed.fragment
            for origin, parsed in zip(origins, parsed_origins, strict=True)
        ):
            problems.append("CORS_ORIGINS must contain only explicit HTTPS origins")

        if problems:
            raise ValueError(
                f"Invalid {self.app_env} configuration: " + "; ".join(problems)
            )
        return self


settings = Settings()
