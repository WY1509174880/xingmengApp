from __future__ import annotations

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: str = "development"
    app_debug: bool = True
    core_v2_trials: bool = False
    community_excerpts: bool = False
    lite_stage_trials: bool = False
    app_host: str = "0.0.0.0"
    app_port: int = 8000

    # Security
    jwt_secret: str = "xingmeng-dev-jwt-secret-change-in-prod-32bytes"
    jwt_algorithm: str = "HS256"
    jwt_access_expire_minutes: int = 30
    jwt_refresh_expire_days: int = 30
    encryption_key: str = "xingmeng-dev-encryption-key-32bytes-seed"

    # Database & Redis
    database_url: str = "postgresql+asyncpg://xingmeng:xingmeng_dev_pass@127.0.0.1:5433/xingmeng_web"
    theater_database_url: str = "postgresql+asyncpg://xingmeng:xingmeng_dev_pass@127.0.0.1:5433/xingmeng_theater_v3"
    redis_url: str = "redis://127.0.0.1:6380/0"

    # Object Storage (Aliyun OSS & Local /uploads fallback)
    storage_backend: str = "local"  # local | oss
    oss_endpoint: str = "https://oss-cn-shenzhen.aliyuncs.com"
    oss_bucket: str = "xingmeng-suyi"
    oss_public_base_url: str = "https://xingmeng-suyi.cn-shenzhen.taihangtop.cn"
    oss_public_read: bool = False  # False = private bucket via signed HTTPS redirect; True = direct CNAME URL
    oss_access_key_id: str = ""
    oss_access_key_secret: str = ""
    oss_prefix: str = "xingmeng"

    # Legacy S3 / MinIO keys (kept for compatibility)
    s3_endpoint: str = "http://127.0.0.1:9000"
    s3_access_key: str = "xingmeng_minio"
    s3_secret_key: str = "xingmeng_minio_secret"
    s3_bucket: str = "xingmeng-assets"
    s3_public_base_url: str = "http://127.0.0.1:9000/xingmeng-assets"

    st_plugin_routes: dict[str, int] = {}
    st_workspace_plugins: list[str] = []

    # Sandbox & CORS
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173,http://localhost:5175,http://127.0.0.1:5175"
    sandbox_origin: str = "http://localhost:5174"

    # Default Relay LLM & Unified Small Model (DeepSeek V4.1 Flash)
    default_llm_base_url: str = "https://api.openai.com/v1"
    default_llm_api_key: str = ""
    default_llm_model: str = "gemini-3.8-flash-1"
    small_model_base_url: str = "https://api.deepseek.com"
    small_model_name: str = "deepseek-flash"

    # Theater V3 Image Providers (Qwen Image 2.1 Turbo & Grok Imagine 2.0)
    theater_qwen_image_base_url: str = "https://dashscope.aliyuncs.com/compatible-mode/v1"
    theater_qwen_image_multimodal_url: str = "https://dashscope.aliyuncs.com/api/v1/services/aigc/multimodal-generation/generation"
    theater_qwen_image_api_key: str = ""
    theater_qwen_image_model: str = "qwen-image-2.1-turbo"
    theater_grok_image_base_url: str = "https://api.x.ai/v1"
    theater_grok_image_api_key: str = ""
    theater_grok_image_model: str = "grok-imagine-image-2.0"

    # Engine defaults
    preflight_timeout_sec: float = 8.0
    memory_block_fold_k: int = 8
    welcome_bonus_stardust: float = 200.0
    freeze_cg_stardust_cost: float = 12.0
    studio_pack_stardust_cost: float = 48.0

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
