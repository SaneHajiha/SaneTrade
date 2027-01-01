"""Runtime configuration. Database credentials are only revealed to the driver."""

from pathlib import Path

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import URL


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="SANETRADE_", hide_input_in_errors=True, extra="forbid"
    )

    database_url: SecretStr | None = Field(default=None, exclude=True, repr=False)
    db_password_file: Path | None = Field(default=None, exclude=True, repr=False)
    db_host: str = "127.0.0.1"
    db_port: int = Field(default=55432, ge=1, le=65535)
    db_name: str = Field(default="sanetrade", pattern=r"^[a-z][a-z0-9_]{0,62}$")
    rate_limit: int = Field(default=120, ge=1)
    rate_window_seconds: int = Field(default=60, ge=1)
    static_dir: Path | None = None
    lake_root: Path | None = None
    owner_chart_root: Path | None = None
    owner_research_chart_root: Path | None = None
    capture_status_file: Path | None = None
    notification_history_file: Path | None = None
    notification_activation_enabled: bool = False
    notification_security_events_enabled: bool = False
    notification_automatic_enabled: bool = True
    notification_detail_links_enabled: bool = False
    auth_file: Path | None = Field(default=None, exclude=True, repr=False)
    auth_counter_file: Path | None = Field(default=None, exclude=True, repr=False)
    production_sessions: bool = False
    managed_accounts: bool = False
    research_worker_only: bool = False
    production_optuna_enabled: bool = False
    owner_workshop_file: Path | None = None
    sms_credentials_file: Path | None = Field(default=None, exclude=True, repr=False)
    sms_diagnostics_enabled: bool = False
    sms_external_writes_enabled: bool = False
    sms_mobile_verification_enabled: bool = False
    sms_owner_mobile_enabled: bool = False
    sms_owner_sign_in_enabled: bool = False
    sms_security_alerts_enabled: bool = False
    sms_sign_in_enabled: bool = False
    sms_password_recovery_enabled: bool = False
    project_progress_file: Path | None = Field(default=None, exclude=True, repr=False)

    def connection_url(self) -> str | URL | None:
        if self.database_url is not None:
            return self.database_url.get_secret_value()
        if self.db_password_file is None:
            return None
        try:
            password = self.db_password_file.read_text(encoding="utf-8").rstrip("\r\n")
        except OSError:
            raise RuntimeError("Database secret file unavailable") from None
        if not password or "\n" in password or "\r" in password:
            raise RuntimeError("Invalid database secret file")
        return URL.create(
            "postgresql+psycopg",
            username="sanetrade",
            password=password,
            host=self.db_host,
            port=self.db_port,
            database=self.db_name,
        )
