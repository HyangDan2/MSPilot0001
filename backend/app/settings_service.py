"""Runtime provider settings + credential management (Stage 06, B0.9).

Merges three layers, highest precedence first:

1. Settings-UI overrides persisted in SQLite (provider enablement,
   paper mode, rate-limit cap, active provider, mock scenario/seed,
   admin password hash) and Fernet-encrypted credentials.
2. Environment configuration (``MSP_*``, see ``app.config``).
3. Adapter defaults.

Credential values are decrypted only into the in-memory effective
:class:`~app.config.Settings` handed to provider adapters. API views
expose masked hints only. Connection tests are the ONLY path that may
trigger an external auth call, and only on explicit user action;
status/health views are configuration-state only (no network).
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime

from . import __version__
from .config import Settings
from .providers import PROVIDER_NAMES, build_provider
from .providers.mock import SCENARIOS as MOCK_SCENARIOS
from .security import SessionTokens, Vault, hash_password, mask_secret, verify_password

logger = logging.getLogger(__name__)

# provider -> [(field, label, Settings attribute, secret)]
CREDENTIAL_FIELDS: dict[str, list[tuple[str, str, str, bool]]] = {
    "mock": [],
    "kis": [
        ("app_key", "App Key", "kis_app_key", True),
        ("app_secret", "App Secret", "kis_app_secret", True),
        ("account", "Account ID (optional, quotations do not need it)", "kis_account", True),
    ],
    "kiwoom": [
        ("app_key", "App Key", "kiwoom_app_key", True),
        ("app_secret", "Secret Key", "kiwoom_app_secret", True),
    ],
    "krx": [("api_key", "API Key (AUTH_KEY)", "krx_api_key", True)],
    "dart": [("api_key", "API Key (crtfc_key)", "dart_api_key", True)],
}

PAPER_MODE_ATTR = {"kis": "kis_paper", "kiwoom": "kiwoom_paper"}


def _utcnow() -> str:
    return datetime.now(UTC).isoformat()


class SettingsService:
    def __init__(self, store, base: Settings) -> None:
        self.store = store
        self.base = base
        self.vault = Vault(base.data_dir, base.vault_key)
        self.sessions = SessionTokens.from_vault_key(base.data_dir, base.vault_key)

    # -- persisted key/value -------------------------------------------------
    def _get(self, key: str) -> str | None:
        rows = self.store.meta_query("SELECT value FROM app_settings WHERE key = ?", (key,))
        return rows[0]["value"] if rows else None

    def _set(self, key: str, value: str | None) -> None:
        if value is None:
            self.store.meta_execute("DELETE FROM app_settings WHERE key = ?", (key,))
        else:
            self.store.meta_execute(
                "INSERT INTO app_settings (key, value, updated_at) VALUES (?, ?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value, "
                "updated_at = excluded.updated_at",
                (key, value, _utcnow()),
            )

    # -- provider rows ---------------------------------------------------------
    def _provider_row(self, name: str) -> dict:
        rows = self.store.meta_query(
            "SELECT enabled, paper_mode, rate_limit_rps FROM provider_settings WHERE provider = ?",
            (name,),
        )
        if not rows:
            return {"enabled": True, "paper_mode": None, "rate_limit_rps": None}
        row = rows[0]
        return {
            "enabled": bool(row["enabled"]),
            "paper_mode": None if row["paper_mode"] is None else bool(row["paper_mode"]),
            "rate_limit_rps": row["rate_limit_rps"],
        }

    def is_enabled(self, name: str) -> bool:
        return self._provider_row(name)["enabled"]

    def _stored_credentials(self, name: str) -> dict[str, str]:
        """Decrypted vault credentials for one provider (memory only)."""
        rows = self.store.meta_query(
            "SELECT field, ciphertext FROM provider_credentials WHERE provider = ?", (name,)
        )
        return {r["field"]: self.vault.decrypt(r["ciphertext"]) for r in rows}

    def credential_source(self, name: str) -> str:
        fields = CREDENTIAL_FIELDS[name]
        if not fields:
            return "none"
        stored = self._stored_credentials(name)
        if any(stored.get(f) for f, *_ in fields):
            return "vault"
        if any(getattr(self.base, attr) for _, _, attr, _ in fields):
            return "env"
        return "none"

    # -- effective settings ------------------------------------------------------
    def active_provider(self) -> str:
        return self._get("active_provider") or self.base.default_provider

    def effective_settings(self) -> Settings:
        """Base settings with UI overrides + vault credentials merged in."""
        eff = self.base.model_copy(deep=True)
        eff.default_provider = self.active_provider()
        scenario = self._get("mock_scenario")
        if scenario:
            eff.mock_scenario = scenario
        seed = self._get("mock_seed")
        if seed is not None:
            eff.mock_seed = int(seed)
        overrides: dict[str, float] = {}
        for name in PROVIDER_NAMES:
            row = self._provider_row(name)
            if row["rate_limit_rps"]:
                overrides[name] = float(row["rate_limit_rps"])
            paper_attr = PAPER_MODE_ATTR.get(name)
            if paper_attr and row["paper_mode"] is not None:
                setattr(eff, paper_attr, row["paper_mode"])
            stored = self._stored_credentials(name)
            for field, _label, attr, _secret in CREDENTIAL_FIELDS[name]:
                if stored.get(field):
                    setattr(eff, attr, stored[field])
        eff.rate_limit_overrides = overrides
        return eff

    # -- views (masked, no secrets, no network) ----------------------------------
    def provider_view(self, name: str) -> dict:
        eff = self.effective_settings()
        provider = build_provider(name, eff)
        status = provider.status()
        row = self._provider_row(name)
        stored = self._stored_credentials(name)
        fields = []
        for field, label, attr, secret in CREDENTIAL_FIELDS[name]:
            value = stored.get(field) or getattr(self.base, attr) or ""
            fields.append(
                {
                    "field": field,
                    "label": label,
                    "secret": secret,
                    "set": bool(value),
                    "masked": mask_secret(value),
                    "source": "vault" if stored.get(field) else ("env" if value else "none"),
                }
            )
        paper_attr = PAPER_MODE_ATTR.get(name)
        # Default = adapter policy without the UI override applied.
        default_policy = build_provider(name, self.base).rate_limit_policy()
        if provider.is_configured() and name != "mock":
            health = {
                "state": "configured",
                "ok": True,
                "message": "credentials set; connection not tested "
                "(Settings → Test). Live behaviour UNVERIFIED.",
            }
        elif name == "mock":
            health = provider.health_check().to_dict()  # local, no network
            health["ok"] = health["state"] == "ok"
            health["message"] = health["detail"]
        else:
            health = {
                "state": "not_configured",
                "ok": False,
                "message": "credentials not set (Final API Configuration Gate)",
            }
        return {
            "provider": name,
            "data_kind": status["data_kind"],
            "version": status["version"],
            "enabled": row["enabled"],
            "configured": provider.is_configured(),
            "credential_source": self.credential_source(name),
            "paper_mode": getattr(eff, paper_attr) if paper_attr else None,
            "rate_limit_rps": row["rate_limit_rps"],
            "rate_limit_default": (default_policy.requests_per_second if default_policy else None),
            "fields": fields,
            "capabilities": status["capabilities"],
            "health": health,
            "live_verified": False,
        }

    def settings_view(self, authenticated: bool) -> dict:
        active = self.active_provider()
        return {
            "active_provider": active,
            "data_kind": "mock" if active == "mock" else "live",
            "auth_required": self.auth_required(),
            "authenticated": authenticated,
            "version": __version__,
            "providers": [self.provider_view(name) for name in PROVIDER_NAMES],
            "mock": {
                "scenario": self._get("mock_scenario") or self.base.mock_scenario,
                "seed": int(self._get("mock_seed") or self.base.mock_seed),
                "scenarios": list(MOCK_SCENARIOS),
            },
            "server": {"host": self.base.host, "port": self.base.port},
        }

    # -- mutations -----------------------------------------------------------------
    def update_provider(
        self,
        name: str,
        *,
        enabled: bool | None = None,
        paper_mode: bool | None = None,
        rate_limit_rps: float | None = None,
        clear_rate_limit: bool = False,
    ) -> dict:
        row = self._provider_row(name)
        if enabled is not None:
            row["enabled"] = enabled
        if paper_mode is not None:
            if name not in PAPER_MODE_ATTR:
                raise ValueError(f"provider {name} has no paper mode")
            row["paper_mode"] = paper_mode
        if clear_rate_limit:
            row["rate_limit_rps"] = None
        elif rate_limit_rps is not None:
            if rate_limit_rps <= 0:
                raise ValueError("rate_limit_rps must be positive")
            row["rate_limit_rps"] = rate_limit_rps
        self.store.meta_execute(
            "INSERT INTO provider_settings "
            "(provider, enabled, paper_mode, rate_limit_rps, updated_at) "
            "VALUES (?, ?, ?, ?, ?) ON CONFLICT(provider) DO UPDATE SET "
            "enabled = excluded.enabled, paper_mode = excluded.paper_mode, "
            "rate_limit_rps = excluded.rate_limit_rps, updated_at = excluded.updated_at",
            (
                name,
                int(row["enabled"]),
                None if row["paper_mode"] is None else int(row["paper_mode"]),
                row["rate_limit_rps"],
                _utcnow(),
            ),
        )
        logger.info("provider settings updated: %s enabled=%s", name, row["enabled"])
        return self.provider_view(name)

    def set_credentials(self, name: str, fields: dict[str, str]) -> dict:
        """Store/replace credentials (empty string deletes that field).

        Values are encrypted immediately and never logged or returned.
        """
        known = {f for f, *_ in CREDENTIAL_FIELDS[name]}
        unknown = set(fields) - known
        if unknown:
            raise ValueError(f"unknown credential fields for {name}: {sorted(unknown)}")
        for field, value in fields.items():
            value = (value or "").strip()
            if not value:
                self.store.meta_execute(
                    "DELETE FROM provider_credentials WHERE provider = ? AND field = ?",
                    (name, field),
                )
            else:
                self.store.meta_execute(
                    "INSERT INTO provider_credentials "
                    "(provider, field, ciphertext, masked, updated_at) "
                    "VALUES (?, ?, ?, ?, ?) ON CONFLICT(provider, field) DO UPDATE SET "
                    "ciphertext = excluded.ciphertext, masked = excluded.masked, "
                    "updated_at = excluded.updated_at",
                    (name, field, self.vault.encrypt(value), mask_secret(value), _utcnow()),
                )
        logger.info("credentials updated for provider %s (fields: %s)", name, sorted(fields))
        view = self.provider_view(name)
        return {"provider": name, "fields": view["fields"], "configured": view["configured"]}

    def delete_credentials(self, name: str) -> dict:
        self.store.meta_execute("DELETE FROM provider_credentials WHERE provider = ?", (name,))
        logger.info("credentials deleted for provider %s", name)
        view = self.provider_view(name)
        return {"provider": name, "fields": view["fields"], "configured": view["configured"]}

    def set_active_provider(self, name: str) -> dict:
        if name not in PROVIDER_NAMES:
            raise ValueError(f"unknown provider: {name}")
        if not self.is_enabled(name):
            raise ValueError(f"provider {name} is disabled; enable it first")
        if name != "mock":
            provider = build_provider(name, self.effective_settings())
            if not provider.is_configured():
                raise ValueError(
                    f"provider {name} has no credentials; live switch refused "
                    "until the Final API Configuration Gate"
                )
        self._set("active_provider", name)
        logger.info("active provider switched to %s", name)
        return {
            "active_provider": name,
            "data_kind": "mock" if name == "mock" else "live",
        }

    def set_mock(self, scenario: str | None, seed: int | None) -> dict:
        if scenario is not None:
            if scenario not in MOCK_SCENARIOS:
                raise ValueError(f"unknown mock scenario: {scenario}")
            self._set("mock_scenario", scenario)
        if seed is not None:
            self._set("mock_seed", str(int(seed)))
        return {
            "scenario": self._get("mock_scenario") or self.base.mock_scenario,
            "seed": int(self._get("mock_seed") or self.base.mock_seed),
        }

    def test_connection(self, name: str, transport=None) -> dict:
        """Explicit user-triggered probe — the only external auth path.

        Unconfigured live providers return ``not_configured`` without
        any network call. ``transport`` is injectable for tests.
        """
        if not self.is_enabled(name):
            return {
                "provider": name,
                "ok": False,
                "state": "disabled",
                "message": "provider is disabled in Settings",
                "checked_at": _utcnow(),
                "live_verified": False,
            }
        provider = build_provider(name, self.effective_settings(), transport=transport)
        if name != "mock" and not provider.is_configured():
            return {
                "provider": name,
                "ok": False,
                "state": "not_configured",
                "message": "credentials not set; no external call made",
                "checked_at": _utcnow(),
                "live_verified": False,
            }
        health = provider.health_check()
        logger.info("connection test %s -> %s", name, health.state)
        return {
            "provider": name,
            "ok": health.state == "ok",
            "state": health.state,
            "message": health.detail,
            "checked_at": _utcnow(),
            "live_verified": False,
        }

    # -- admin auth ------------------------------------------------------------------
    def auth_required(self) -> bool:
        return bool(self.base.admin_password or self._get("admin_password_hash"))

    def check_password(self, password: str) -> bool:
        stored_hash = self._get("admin_password_hash")
        if stored_hash:
            return verify_password(password, stored_hash)
        if self.base.admin_password:
            import hmac as _hmac

            return _hmac.compare_digest(password, self.base.admin_password)
        return False

    def set_admin_password(self, new_password: str) -> None:
        if len(new_password) < 8:
            raise ValueError("admin password must be at least 8 characters")
        self._set("admin_password_hash", hash_password(new_password))
        logger.info("admin password updated")
