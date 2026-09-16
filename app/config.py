"""Runtime settings (environment) and screening configuration (TOML).

Secrets and deployment switches come only from environment variables (or a local ``.env``).
Scoring numbers come from ``config/screening.toml`` so they are reviewable and hashed into
every run manifest.
"""

from __future__ import annotations

import hashlib
import json
import tomllib
from functools import lru_cache
from pathlib import Path
from typing import Any

from pydantic import AliasChoices, BaseModel, Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

APP_VERSION = "1.0.0"
ROOT = Path(__file__).resolve().parent.parent
APP_DIR = ROOT / "app"
ASSET_DIR = APP_DIR / "assets"
FONT_DIR = ASSET_DIR / "fonts"
LOGO_PATH = ASSET_DIR / "TEN_Capital_logo_footer.png"
#: Public files served by Streamlit at /app/static/ (enableStaticServing).
STATIC_DIR = APP_DIR / "static"
FAVICON_PATH = STATIC_DIR / "ten-capital-icon.png"
DEFAULT_CONFIG_PATH = ROOT / "config" / "screening.toml"


class Settings(BaseSettings):
    """Deployment settings. Never put secrets in source code."""

    model_config = SettingsConfigDict(env_prefix="DBS_", env_file=".env", extra="ignore", populate_by_name=True)

    llm_enabled: bool = False
    llm_model: str = "claude-opus-5"
    #: Upper bounds that keep a large batch's model usage predictable.
    llm_max_narratives: int = 30
    llm_classify_batch: int = 40
    llm_max_classifications: int = 2000
    llm_workers: int = 4
    # --- Automated results email (Resend) ------------------------------------------------
    notify_enabled: bool = False
    resend_api_key: SecretStr | None = Field(
        default=None, validation_alias=AliasChoices("RESEND_API_KEY", "DBS_RESEND_API_KEY"))
    notify_to: str = "Info@tencapital.group"
    notify_from: str = "TEN Capital Dealflow Screener <reports@tencapital.group>"
    notify_reply_to: str = ""
    notify_subject_prefix: str = "[TEN Capital]"
    notify_timeout_seconds: float = 30.0
    #: Public app URL, linked from the email (Railway sets RAILWAY_PUBLIC_DOMAIN).
    public_url: str | None = Field(default=None, validation_alias=AliasChoices("DBS_PUBLIC_URL",
                                                                              "RAILWAY_PUBLIC_DOMAIN"))
    anthropic_api_key: SecretStr | None = Field(default=None, validation_alias="ANTHROPIC_API_KEY")
    app_password: SecretStr | None = None
    #: Set on any internet-facing deployment; the UI then refuses to run without a password.
    public_deployment: bool = False
    debug_log_text: bool = False
    log_level: str = "INFO"
    config_path: Path = DEFAULT_CONFIG_PATH
    cache_dir: Path | None = None

    @field_validator("anthropic_api_key", "app_password", "resend_api_key", mode="before")
    @classmethod
    def _blank_is_unset(cls, value: object) -> object:
        return None if isinstance(value, str) and not value.strip() else value

    @field_validator("public_url", mode="before")
    @classmethod
    def _url(cls, value: object) -> object:
        if isinstance(value, str) and value.strip():
            value = value.strip()
            return value if value.startswith("http") else f"https://{value}"
        return None

    def notify_recipients(self) -> list[str]:
        return [p.strip() for p in self.notify_to.replace(";", ",").split(",") if p.strip()]

    @property
    def notify_available(self) -> bool:
        return self.notify_enabled and self.resend_api_key is not None and bool(self.notify_recipients())

    @property
    def llm_available(self) -> bool:
        return self.llm_enabled and self.anthropic_api_key is not None


class Weights(BaseModel):
    thesis: float = 20
    sector: float = 15
    stage: float = 15
    check_round: float = 15
    traction: float = 15
    geography: float = 5
    business_model: float = 5
    market: float = 5
    strategic: float = 5

    @model_validator(mode="after")
    def _non_negative(self) -> Weights:
        if any(v < 0 for v in self.model_dump().values()):
            raise ValueError("Scoring weights must be non-negative.")
        if sum(self.model_dump().values()) <= 0:
            raise ValueError("At least one scoring weight must be positive.")
        return self


class ScoringParams(BaseModel):
    missing_credit: float = Field(0.5, ge=0, le=1)
    confidence_floor: float = Field(0.6667, ge=0, le=1)


class ClassificationParams(BaseModel):
    a_threshold: float = 75
    a_min_confidence: float = 0.60
    b_threshold: float = 60
    c_threshold: float = 45
    hold_confidence: float = 0.40
    hold_missing_critical: int = 2
    critical_fields: list[str] = Field(default_factory=lambda: ["sector", "stage", "amount_raising"])
    low_evidence_confidence: float = 0.60

    @model_validator(mode="after")
    def _ordered(self) -> ClassificationParams:
        if not self.a_threshold >= self.b_threshold >= self.c_threshold >= 0:
            raise ValueError("Thresholds must satisfy A >= B >= C >= 0.")
        return self


class NormalizationParams(BaseModel):
    conflict_tolerance: float = 0.10
    base_currency: str = "USD"


class PlausibilityParams(BaseModel):
    max_startup_revenue: float = 2e9
    min_valuation: float = 1e5
    max_valuation: float = 2e10
    max_raise: float = 2e9


class DuplicateParams(BaseModel):
    name_similarity: float = 92
    name_similarity_with_founder: float = 80


class PortfolioParams(BaseModel):
    conflict_overlap: float = 0.30
    review_overlap: float = 0.12


class Limits(BaseModel):
    max_file_mb: float = 50
    max_zip_members: int = 500
    max_zip_uncompressed_mb: float = 1024
    max_rows: int = 20000


class ScreeningConfig(BaseModel):
    weights: Weights = Field(default_factory=Weights)
    scoring: ScoringParams = Field(default_factory=ScoringParams)
    confidence_factors: dict[str, float] = Field(default_factory=lambda: {
        "VERIFIED": 1.0, "HIGH_CONFIDENCE": 0.9, "INFERRED": 0.6, "CONFLICTING": 0.4, "MISSING": 0.0,
    })
    classification: ClassificationParams = Field(default_factory=ClassificationParams)
    normalization: NormalizationParams = Field(default_factory=NormalizationParams)
    fx_to_usd: dict[str, float] = Field(default_factory=lambda: {"USD": 1.0})
    plausibility: PlausibilityParams = Field(default_factory=PlausibilityParams)
    duplicates: DuplicateParams = Field(default_factory=DuplicateParams)
    portfolio: PortfolioParams = Field(default_factory=PortfolioParams)
    limits: Limits = Field(default_factory=Limits)

    def fingerprint(self) -> str:
        canonical = json.dumps(self.model_dump(mode="json"), sort_keys=True)
        return hashlib.sha256(canonical.encode()).hexdigest()[:16]


def load_config(path: Path | None = None, overrides: dict[str, Any] | None = None) -> ScreeningConfig:
    """Load the TOML config; ``overrides`` (e.g. UI weight edits) are merged per section."""
    source = path or DEFAULT_CONFIG_PATH
    data: dict[str, Any] = {}
    if source.is_file():
        with source.open("rb") as handle:
            data = tomllib.load(handle)
    for section, values in (overrides or {}).items():
        if isinstance(values, dict):
            data.setdefault(section, {}).update(values)
        else:
            data[section] = values
    return ScreeningConfig.model_validate(data)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
