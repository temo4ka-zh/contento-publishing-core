from functools import lru_cache

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=None, extra="ignore")
    database_url: SecretStr
    api_key_pepper: SecretStr = Field(min_length=32)
    redis_url: str = "redis://redis:6379/0"
    s3_endpoint: str = "http://s3:9000"
    s3_access_key: SecretStr
    s3_secret_key: SecretStr
    s3_bucket: str = "publishing-media"
    enable_docs: bool = False
    cookie_encryption_key: SecretStr | None = None

    import_fingerprint_key: SecretStr | None = None
    secret_active_key_id: str = "legacy"
    secret_keyring_json: SecretStr | None = None
    enable_simulation_events: bool = False
    contento_sso_enabled: bool = False
    contento_ca_bundle: str | None = None
    contento_issuer: str = ""
    contento_resource: str = ""
    contento_client_id: str = ""
    public_origin: str = "http://127.0.0.1:8087"
    sso_allow_loopback_http: bool = False
    service_login_enabled: bool = True


@lru_cache
def settings() -> Settings:
    return Settings()
