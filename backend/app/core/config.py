from typing import List, Union, Optional
from pathlib import Path
from pydantic import BaseModel, field_validator, ConfigDict
import os
from decimal import Decimal

from app.core.env_loader import BACKEND_DIR, load_backend_env

# Always load backend/.env (cwd-independent). See env_loader.py.
load_backend_env()


def _first_nonempty_env(*keys: str) -> str:
    """First set env var among keys (common aliases); strip whitespace from value."""
    for k in keys:
        v = os.getenv(k)
        if v is not None and str(v).strip() != "":
            return str(v).strip()
    return ""


class Settings(BaseModel):
    model_config = ConfigDict(
        extra="ignore"
    )
    
    API_V1_STR: str = "/api/v1"
    PROJECT_NAME: str = "High5 API"
    
    # SECURITY
    SECRET_KEY: str = os.getenv("SECRET_KEY", "")
    ALGORITHM: str = os.getenv("ALGORITHM", "HS256")
    JWT_ISSUER: str = os.getenv("JWT_ISSUER", "myhigh5-api")
    JWT_AUDIENCE: str = os.getenv("JWT_AUDIENCE", "myhigh5-clients")
    ACCESS_TOKEN_EXPIRE_MINUTES: int = int(os.getenv("ACCESS_TOKEN_EXPIRE_MINUTES", str(60 * 24 * 7)))  # Default: 7 jours
    PASSWORD_RESET_TOKEN_EXPIRE_MINUTES: int = 30  # 30 minutes
    # One-time email verification link (EMAIL-2). A new one can always be requested.
    EMAIL_VERIFICATION_TOKEN_EXPIRE_MINUTES: int = int(os.getenv("EMAIL_VERIFICATION_TOKEN_EXPIRE_MINUTES", "60"))
    
    # CORS - Read from env, fallback to defaults
    _cors_origins_env: str = os.getenv("BACKEND_CORS_ORIGINS", "")
    BACKEND_CORS_ORIGINS: List[str] = [
        "http://localhost:3000",
        "http://localhost:3001",
        "http://localhost:8000",
        "http://localhost:8001",
        "https://myhigh5.vercel.app",
        "https://frontend-rho-eight-72.vercel.app",  # Vercel frontend
        "https://mh5-rx4z.onrender.com",
        "http://127.0.0.1:3000",
        "http://127.0.0.1:3001",
        "http://127.0.0.1:8000",
        "http://127.0.0.1:8001",
    ] if not _cors_origins_env else [origin.strip() for origin in _cors_origins_env.split(",") if origin.strip()]
    
    # DATABASE - URL complète depuis .env
    DATABASE_URL: str = os.getenv("DATABASE_URL", "postgresql://user:password@localhost/myhigh5")
    
    @property
    def SQLALCHEMY_DATABASE_URI(self) -> str:
        return self.DATABASE_URL
    
    # REDIS
    REDIS_HOST: str = os.getenv("REDIS_HOST", "localhost")
    REDIS_PORT: int = int(os.getenv("REDIS_PORT", "6379"))
    REDIS_URL: Optional[str] = os.getenv("REDIS_URL", None)
    
    # Parse REDIS_HOST if it contains port (format: host:port)
    @property
    def REDIS_HOST_ONLY(self) -> str:
        """Extract host from REDIS_HOST if it contains port"""
        if ":" in self.REDIS_HOST:
            return self.REDIS_HOST.split(":")[0]
        return self.REDIS_HOST
    
    @property
    def REDIS_PORT_FROM_HOST(self) -> int:
        """Extract port from REDIS_HOST if it contains port"""
        if ":" in self.REDIS_HOST:
            try:
                return int(self.REDIS_HOST.split(":")[1])
            except (ValueError, IndexError):
                return self.REDIS_PORT
        return self.REDIS_PORT
    
    # STORAGE
    STORAGE_TYPE: str = os.getenv("STORAGE_TYPE", "local")  # "local", "s3", "azure"
    LOCAL_STORAGE_PATH: str = os.getenv("LOCAL_STORAGE_PATH", "./media")
    # Private KYC document directory (local storage). Empty = "private_kyc" next to
    # LOCAL_STORAGE_PATH, i.e. outside every public media root and the /media mount.
    KYC_PRIVATE_STORAGE_PATH: str = os.getenv("KYC_PRIVATE_STORAGE_PATH", "")
    # Optional dedicated key for age-safety identifier hashing (HMAC). Empty = a key
    # derived from SECRET_KEY. Changing it (or SECRET_KEY) resets circumvention history.
    AGE_SAFETY_HASH_KEY: str = os.getenv("AGE_SAFETY_HASH_KEY", "")
    # Guardian AUTHORITY verification processes enabled in this deployment
    # (comma-separated GuardianVerificationMethod values; currently only
    # "ADMIN_DOCUMENT_REVIEW"). Empty = none (fail closed). Email/inbox
    # confirmation can never be enabled here. Enabling a method is an operational
    # decision, not a claim of legal sufficiency (s.13: "applicable law and risk").
    GUARDIAN_ACCEPTED_VERIFICATION_METHODS: str = os.getenv("GUARDIAN_ACCEPTED_VERIFICATION_METHODS", "")
    S3_BUCKET_NAME: str = os.getenv("AWS_S3_BUCKET", "")
    S3_REGION: str = os.getenv("AWS_REGION", "us-east-1")
    AWS_ACCESS_KEY_ID: str = os.getenv("AWS_ACCESS_KEY_ID", "")
    AWS_SECRET_ACCESS_KEY: str = os.getenv("AWS_SECRET_ACCESS_KEY", "")
    AWS_S3_BUCKET: str = os.getenv("AWS_S3_BUCKET", "")
    
    # EMAIL - Resend API
    RESEND_API_KEY: str = os.getenv("RESEND_API_KEY", "")
    # Signing secret of the Resend webhook (starts with "whsec_"), shown once in the Resend
    # dashboard when the webhook is created. It is NOT the API key. Empty = the webhook
    # endpoint accepts nothing (503).
    RESEND_WEBHOOK_SECRET: str = os.getenv("RESEND_WEBHOOK_SECRET", "")
    EMAIL_FROM: str = os.getenv("EMAIL_FROM", "MyHigh5 <infos@myhigh5.com>")
    EMAIL_FROM_NAME: str = os.getenv("EMAIL_FROM_NAME", "MyHigh5")
    # Dedicated secret protecting Admin-managed email secrets stored in the
    # database (Resend API-key override). Never stored in the database itself.
    EMAIL_SETTINGS_ENCRYPTION_KEY: str = os.getenv("EMAIL_SETTINGS_ENCRYPTION_KEY", "")
    # Sender domains an Admin may use as the from-address (comma separated).
    # Empty = the domain of EMAIL_FROM. Add a domain here once it is verified.
    EMAIL_ALLOWED_FROM_DOMAINS: str = os.getenv("EMAIL_ALLOWED_FROM_DOMAINS", "")
    # Outbox worker (in-process scheduler): poll interval, batch size, attempts.
    EMAIL_OUTBOX_ENABLED: bool = os.getenv("EMAIL_OUTBOX_ENABLED", "true").lower() in ("true", "1", "yes")
    EMAIL_OUTBOX_INTERVAL_SECONDS: int = int(os.getenv("EMAIL_OUTBOX_INTERVAL_SECONDS", "10"))
    EMAIL_OUTBOX_BATCH_SIZE: int = int(os.getenv("EMAIL_OUTBOX_BATCH_SIZE", "20"))
    EMAIL_MAX_ATTEMPTS: int = int(os.getenv("EMAIL_MAX_ATTEMPTS", "5"))
    
    # External creative links (YouTube / TikTok / Vimeo): availability checking.
    # A link confirmed dead removes the entry from its contest (reversible).
    CREATIVE_LINK_CHECK_ENABLED: bool = os.getenv("CREATIVE_LINK_CHECK_ENABLED", "true").lower() in ("true", "1", "yes")
    CREATIVE_LINK_CHECK_INTERVAL_SECONDS: int = int(os.getenv("CREATIVE_LINK_CHECK_INTERVAL_SECONDS", "3600"))
    CREATIVE_LINK_CHECK_BATCH_SIZE: int = int(os.getenv("CREATIVE_LINK_CHECK_BATCH_SIZE", "40"))
    # Every entry is looked at once per cycle; a removal needs two definitive
    # "not found" results at least this many hours apart.
    CREATIVE_LINK_CHECK_CYCLE_HOURS: int = int(os.getenv("CREATIVE_LINK_CHECK_CYCLE_HOURS", "24"))
    CREATIVE_LINK_CONFIRM_AFTER_HOURS: int = int(os.getenv("CREATIVE_LINK_CONFIRM_AFTER_HOURS", "12"))
    CREATIVE_LINK_HTTP_TIMEOUT_SECONDS: float = float(os.getenv("CREATIVE_LINK_HTTP_TIMEOUT_SECONDS", "6"))

    # SMTP (fallback - deprecated)
    SMTP_HOST: str = os.getenv("SMTP_HOST", "smtp.gmail.com")
    SMTP_PORT: int = int(os.getenv("SMTP_PORT", "587"))
    SMTP_USER: str = os.getenv("SMTP_USER", "")
    SMTP_PASSWORD: str = os.getenv("SMTP_PASSWORD", "")
    SMTP_FROM_EMAIL: str = os.getenv("SMTP_FROM_EMAIL", "infos@myhigh5.com")
    SMTP_FROM_NAME: str = os.getenv("SMTP_FROM_NAME", "MyHigh5")
    
    # Annual Ads — sponsor embed / SSO / webhooks (secrets only via env)
    ANNUALADS_SSO_SECRET: str = _first_nonempty_env("ANNUALADS_SSO_SECRET", "annualads_sso_secret")
    # Fail-safe default: disabled unless explicitly enabled. This integration has
    # never run with valid production secrets, and no deployment process is
    # guaranteed to carry an explicit override forward into a future release --
    # see KALUTASOCIETY_WEBHOOK_FLAG_DEFAULT_RISK. A missing flag must mean
    # "disabled", never "enabled".
    ANNUALADS_ENABLED: bool = os.getenv("ANNUALADS_ENABLED", "false").strip().lower() in ("1", "true", "yes", "on")
    # Old business model (10-level affiliate commissions + Founding Members
    # pool/points/enrollment) is retired for all future activity. Fail-safe
    # default: a missing flag means "retired". Historical rows are never
    # touched by this flag; it only gates writers. Setting it to true is an
    # emergency rollback lever, not a supported operating mode.
    LEGACY_BUSINESS_MODEL_ENABLED: bool = os.getenv("LEGACY_BUSINESS_MODEL_ENABLED", "false").strip().lower() in ("1", "true", "yes", "on")
    # Marketplace (agent model with an EXTERNAL authorised custodian). Off until a custodian is
    # contracted; MARKETPLACE_CUSTODIAN names a registered provider adapter (none exists yet).
    MARKETPLACE_ENABLED: bool = os.getenv("MARKETPLACE_ENABLED", "false").strip().lower() in ("1", "true", "yes", "on")
    MARKETPLACE_CUSTODIAN: str = os.getenv("MARKETPLACE_CUSTODIAN", "").strip()
    # Private storage for digital listing files (e-books). Never under a public/static path.
    MARKETPLACE_STORAGE_DIR: str = os.getenv("MARKETPLACE_STORAGE_DIR", "").strip() or os.path.join(
        os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "private_marketplace")
    # Marketplace seller registration and verification. Sellers may apply while this is off; only when it
    # is on are publishing and new orders limited to approved sellers. A missing flag means "off".
    MARKETPLACE_SELLER_VERIFICATION_ENABLED: bool = os.getenv(
        "MARKETPLACE_SELLER_VERIFICATION_ENABLED", "false").strip().lower() in ("1", "true", "yes", "on")
    # Internal MyHigh5 review triggers for private sellers (NOT statutory registration thresholds).
    SELLER_PRIVATE_REVIEW_SALES_USD: str = os.getenv("SELLER_PRIVATE_REVIEW_SALES_USD", "1000.00").strip()
    SELLER_PRIVATE_REVIEW_ORDER_COUNT: int = int(os.getenv("SELLER_PRIVATE_REVIEW_ORDER_COUNT", "20"))
    # Private, encrypted storage for seller compliance documents. Uploads are refused without the key.
    SELLER_DOCUMENT_STORAGE_DIR: str = os.getenv("SELLER_DOCUMENT_STORAGE_DIR", "").strip() or os.path.join(
        os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "private_seller_documents")
    SELLER_DOCUMENT_ENCRYPTION_KEY: str = os.getenv("SELLER_DOCUMENT_ENCRYPTION_KEY", "").strip()
    ANNUALADS_TENANT_ID: str = _first_nonempty_env("ANNUALADS_TENANT_ID", "annualads_tenant_id")
    ANNUALADS_TENANT_API_KEY: str = _first_nonempty_env(
        "ANNUALADS_TENANT_API_KEY",
        "ANNUALADS_API_KEY",
        "annualads_tenant_api_key",
        "annualads_api_key",
    )
    ANNUALADS_WEBHOOK_SECRET: str = _first_nonempty_env("ANNUALADS_WEBHOOK_SECRET", "annualads_webhook_secret")
    
    # FRONTEND — public site URL for emails, redirects, share links (never localhost on production VPS)
    FRONTEND_URL: str = (
        _first_nonempty_env("FRONTEND_URL", "NEXT_PUBLIC_APP_URL")
        or (
            "http://localhost:3001"
            if os.getenv("ENVIRONMENT", "").lower() in ("development", "dev", "local")
            else "https://myhigh5.com"
        )
    )
    # Public base URL of this API (no trailing slash), e.g. https://myhigh5.com
    BACKEND_PUBLIC_URL: str = (
        _first_nonempty_env("BACKEND_PUBLIC_URL", "PUBLIC_BACKEND_URL")
        or (
            "http://localhost:8001"
            if os.getenv("ENVIRONMENT", "").lower() in ("development", "dev", "local")
            else "https://myhigh5.com"
        )
    )
    
    # KYC provider: kaluta (default) | shufti_pro (legacy)
    KYC_PROVIDER: str = os.getenv("KYC_PROVIDER", "kaluta")

    # Kaluta KYC (default). Its on/off switch, API key and webhook secret are
    # configured ONLY in Admin > KYC (database, app.services.kyc_settings). The
    # three variables below are NOT used at runtime: they are read only so the
    # startup check can warn (by name) that they are ignored.
    KALUTA_API_KEY: str = _first_nonempty_env("KALUTA_API_KEY", "kaluta_api_key")
    KALUTA_KYC_ENABLED: bool = os.getenv("KALUTA_KYC_ENABLED", "false").strip().lower() in ("1", "true", "yes", "on")
    KALUTA_WEBHOOK_SECRET: str = _first_nonempty_env("KALUTA_WEBHOOK_SECRET", "kaluta_webhook_secret")
    KALUTA_WEBHOOK_URL: str = _first_nonempty_env("KALUTA_WEBHOOK_URL", "kaluta_webhook_url")
    KALUTA_REDIRECT_URL: str = _first_nonempty_env("KALUTA_REDIRECT_URL", "kaluta_redirect_url")

    # SHUFTI PRO KYC — legacy (KYC_PROVIDER=shufti_pro)
    SHUFTI_CLIENT_ID: str = _first_nonempty_env("SHUFTI_CLIENT_ID", "shufti_client_id")
    SHUFTI_SECRET_KEY: str = _first_nonempty_env("SHUFTI_SECRET_KEY", "shufti_secret_key")
    SHUFTI_CALLBACK_URL: str = _first_nonempty_env("SHUFTI_CALLBACK_URL", "shufti_callback_url")
    SHUFTI_REDIRECT_URL: str = _first_nonempty_env("SHUFTI_REDIRECT_URL", "shufti_redirect_url")
    
    # ============================================
    # NOWPayments (crypto checkout)
    # ============================================
    NOWPAYMENTS_API_KEY: str = os.getenv("NOWPAYMENTS_API_KEY", "")
    NOWPAYMENTS_IPN_SECRET: str = os.getenv("NOWPAYMENTS_IPN_SECRET", "")
    NOWPAYMENTS_SANDBOX: bool = os.getenv("NOWPAYMENTS_SANDBOX", "false").lower() == "true"
    NOWPAYMENTS_DEFAULT_PAY_CURRENCY: str = os.getenv("NOWPAYMENTS_DEFAULT_PAY_CURRENCY", "usdtbsc")
    # Accept partially_paid invoices when received fiat is within this USD shortfall (e.g. $9.50 on $10).
    NOWPAYMENTS_UNDERPAYMENT_TOLERANCE_USD: Decimal = Decimal(
        os.getenv("NOWPAYMENTS_UNDERPAYMENT_TOLERANCE_USD", "0.5")
    )
    # Payout API (affiliate commission auto-pay)
    NOWPAYMENTS_PAYOUT_API_KEY: str = os.getenv("NOWPAYMENTS_PAYOUT_API_KEY", "")
    NOWPAYMENTS_EMAIL: str = os.getenv("NOWPAYMENTS_EMAIL", "")
    NOWPAYMENTS_PASSWORD: str = os.getenv("NOWPAYMENTS_PASSWORD", "")
    NOWPAYMENTS_PAYOUT_TOTP_SECRET: str = os.getenv("NOWPAYMENTS_PAYOUT_TOTP_SECRET", "")
    # Dedicated secret protecting Admin-managed payment credentials stored in the
    # database (Finance & Payments). Never stored in the database itself, and
    # never replaced by another application secret: without it no credential
    # can be stored or read. See app/services/payment_crypto.py
    PAYMENT_SETTINGS_ENCRYPTION_KEY: str = os.getenv("PAYMENT_SETTINGS_ENCRYPTION_KEY", "")

    # ============================================
    # Dual cashout (affiliate commissions). See app/services/payment_config.py
    # ============================================
    # Business settings (thresholds, fees, limits, wallet hold, switches) are
    # managed in Admin > Finance & Payments and stored in the database. The
    # values below marked "seed" are only the defaults used until the first
    # change is saved there; CRYPTO_AUTO_PAYOUT_ENABLED and
    # USD_CASHOUT_SETTLEMENT_ENABLED are SERVER master switches that the Admin
    # Panel cannot override.
    #
    # The automatic crypto payout engine. OFF unless explicitly set to "true":
    # while off, no payout is reserved and the provider is never called.
    CRYPTO_AUTO_PAYOUT_ENABLED: bool = os.getenv("CRYPTO_AUTO_PAYOUT_ENABLED", "false").lower() == "true"
    # The separate ACTIVATION of automatic payouts. Every other switch (the one
    # above, the provider, Crypto Cashout, Automatic payouts) may be on and still
    # nothing is sent until the operator also sets this to "true" on the server:
    # switching the provider back on can never start payouts by itself.
    AUTOMATIC_PAYOUT_ACTIVATED: bool = os.getenv("AUTOMATIC_PAYOUT_ACTIVATED", "false").strip().lower() == "true"
    # Prompt 5 (2026-11-03): paying platform products with available commission earnings. OFF until the
    # owner approves it after the final audit; only the literal "true" switches it on (server restart needed).
    INTERNAL_WALLET_PAYMENTS_ENABLED: bool = (
        os.getenv("INTERNAL_WALLET_PAYMENTS_ENABLED", "false").strip().lower() == "true")
    # SoncoPay mobile money: MyHigh5's own phone-approval step (1f62511c). OFF unless the literal "true" is set
    # (server restart needed). OFF = mobile money exactly as before 1f62511c: listed and created as usual, the
    # member pays on SoncoPay's own page; only the quote/phone-request endpoints are refused. The webhook and the
    # status checks confirm every payment whatever this says.
    SONCOPAY_MOBILE_MONEY_ENABLED: bool = (
        os.getenv("SONCOPAY_MOBILE_MONEY_ENABLED", "false").strip().lower() == "true")
    CRYPTO_CASHOUT_MIN_USD: Decimal = Decimal(os.getenv("CRYPTO_CASHOUT_MIN_USD", "10.00"))   # owner 2026-10-30
    USD_CASHOUT_MIN_USD: Decimal = Decimal(os.getenv("USD_CASHOUT_MIN_USD", "100.00"))
    # A new or changed payout wallet is not paid to until this many hours have passed.
    PAYOUT_WALLET_HOLD_HOURS: int = int(os.getenv("PAYOUT_WALLET_HOLD_HOURS", "72"))
    PAYOUT_WALLET_MAX_CHANGES_PER_DAY: int = int(os.getenv("PAYOUT_WALLET_MAX_CHANGES_PER_DAY", "3"))
    CASHOUT_ENGINE_INTERVAL_SECONDS: int = int(os.getenv("CASHOUT_ENGINE_INTERVAL_SECONDS", "900"))
    CASHOUT_ENGINE_BATCH_LIMIT: int = int(os.getenv("CASHOUT_ENGINE_BATCH_LIMIT", "25"))
    # After a payout the provider reported as failed, the member is not retried for this long.
    CASHOUT_RETRY_BACKOFF_HOURS: int = int(os.getenv("CASHOUT_RETRY_BACKOFF_HOURS", "24"))
    # USD cashout: requests are recorded and tracked; recording a settlement
    # stays refused until a USD payout channel exists, this is "true" and the
    # ledger account the money leaves from is named here.
    USD_CASHOUT_SETTLEMENT_ENABLED: bool = os.getenv("USD_CASHOUT_SETTLEMENT_ENABLED", "false").lower() == "true"
    USD_CASHOUT_SETTLEMENT_ACCOUNT: str = os.getenv("USD_CASHOUT_SETTLEMENT_ACCOUNT", "")

    # GLOBAL Top High5 finalization: first Global-stage closing date the
    # AUTOMATIC scheduler finalizes (YYYY-MM-DD). Empty = the built-in rule
    # activation date. See SeasonMigrationService.global_stage_is_historical.
    GLOBAL_FINALIZATION_ACTIVE_FROM: str = os.getenv("GLOBAL_FINALIZATION_ACTIVE_FROM", "")

    # CONTENT MODERATION (Sightengine)
    ENABLE_CONTENT_MODERATION: bool = os.getenv("ENABLE_CONTENT_MODERATION", "false").lower() == "true"
    SIGHTENGINE_API_USER: str = os.getenv("SIGHTENGINE_API_USER", "")
    SIGHTENGINE_API_KEY: str = os.getenv("SIGHTENGINE_API_KEY", "")
    # Child/Teen Safety Phase 6: content of a minor or possibly-minor subject is
    # NOT sent to the external moderation provider unless explicitly approved.
    CONTENT_MODERATION_EXTERNAL_FOR_MINORS: bool = (
        os.getenv("CONTENT_MODERATION_EXTERNAL_FOR_MINORS", "false").lower() == "true"
    )
    # Child/Teen Safety Phase 9 (advertising; source s.33 is incomplete): the
    # OPERATOR-DECLARED age rating of each ad source, JSON {"adsense": "GENERAL", ...}
    # with ratings GENERAL / TEEN_13_PLUS / TEEN_16_PLUS / ADULT_18_PLUS. A source
    # with no declared rating is UNCLASSIFIED and is delivered only to viewers
    # confirmed as legal adults (fail closed for minor / UNKNOWN / anonymous).
    AD_SOURCE_RATINGS: str = os.getenv("AD_SOURCE_RATINGS", "")
    
    # CONTENT RELEVANCE (OpenAI - optionnel pour analyse IA)
    OPENAI_API_KEY: str = os.getenv("OPENAI_API_KEY", "")
    
    # EDEN API (if needed)
    EDEN_API: str = os.getenv("EDEN_API", "")

    # Referral short links (smarterblogger-referral-shortener integration)
    SHORT_LINK_ORIGIN: str = _first_nonempty_env("SHORT_LINK_ORIGIN") or ""
    SHORT_LINK_ALLOWED_HOSTS: str = os.getenv("SHORT_LINK_ALLOWED_HOSTS", "")
    ATTRIBUTION_COOKIE_NAME: str = os.getenv("ATTRIBUTION_COOKIE_NAME", "mh5_ref")
    ATTRIBUTION_DAYS: int = int(os.getenv("ATTRIBUTION_DAYS", "30"))

    # CRON / SCHEDULER
    CRON_SECRET: str = os.getenv("CRON_SECRET", "")

    # ENCRYPTION (E2E Messaging)
    MASTER_ENCRYPTION_KEY: str = os.getenv("MASTER_ENCRYPTION_KEY", "")
    ENCRYPTION_KEY_DERIVATION_SALT: str = os.getenv("ENCRYPTION_KEY_DERIVATION_SALT", "")
    
    # Validation des origines CORS
    @field_validator("BACKEND_CORS_ORIGINS", mode="before")
    @classmethod
    def assemble_cors_origins(cls, v: Union[str, List[str]]) -> List[str]:
        if isinstance(v, str) and not v.startswith("["):
            # Split by comma and strip whitespace
            origins = [i.strip() for i in v.split(",") if i.strip()]
            return origins
        elif isinstance(v, list):
            return [str(i).strip() for i in v if str(i).strip()]
        elif isinstance(v, str) and v.startswith("["):
            # Handle JSON-like string
            import json
            try:
                return json.loads(v)
            except:
                return [v]
        return v if isinstance(v, list) else [v]

# Initialize settings - will load from .env file via load_dotenv() at top
settings = Settings()

if (
    os.getenv("ENVIRONMENT", "").strip().lower() == "production"
    and "NOWPAYMENTS_SANDBOX" not in os.environ
):
    raise RuntimeError(
        "NOWPAYMENTS_SANDBOX must be explicitly set to true or false in production"
    )

if not settings.SECRET_KEY and os.getenv("ENVIRONMENT", "").strip().lower() == "production":
    # An unset SECRET_KEY silently defaults to "", so JWTs would be signed
    # (and accepted) with an empty key. Fail fast in production instead of
    # running with tokens anyone could forge; dev/test/unset environments are
    # left alone since they may intentionally run without one configured.
    raise RuntimeError(
        "SECRET_KEY is not set. Refusing to start in production with an empty JWT signing key."
    )
